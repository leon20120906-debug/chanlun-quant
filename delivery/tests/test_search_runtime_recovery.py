from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
import gzip
import json
import os
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline import deferred_completion_selection as capture
from chan_recursive_engine.pipeline import joint_endpoint_incumbent as r2
from chan_recursive_engine.pipeline import joint_endpoint_selection as r3
from chan_recursive_engine.pipeline import search_runtime as runtime_module
from chan_recursive_engine.pipeline.search_runtime import (
    RuntimeBudgetIncomplete,
    SearchRuntime,
    checkpointed_classifier,
    runtime_cached,
    use_search_runtime,
)


def _runtime_kwargs(root: Path, **overrides):
    values = {
        "input_rows": [{"idx": 1, "p1": 1.0, "p2": 2.0}],
        "algorithm_revision": "v53-test-rule",
        "mode": "cold_full",
        "scope_binding": {"level": "L0", "scope_revision": "scope-a"},
        "budget_seconds": 30.0,
        "checkpoint_root": root,
    }
    values.update(overrides)
    return values


def _read_gzip_json(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def _write_gzip_json(path: Path, value) -> None:
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))


def _legacy_encode(value):
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return {"@": "float", "v": value.hex()}
    if is_dataclass(value) and not isinstance(value, type):
        name = type(value).__module__ + "." + type(value).__name__
        return {
            "@": "state",
            "name": name,
            "v": _legacy_encode(
                {field.name: getattr(value, field.name) for field in fields(value)}
            ),
        }
    if isinstance(value, Mapping):
        return {
            "@": "counter" if isinstance(value, Counter) else "dict",
            "v": [
                [_legacy_encode(key), _legacy_encode(item)]
                for key, item in value.items()
            ],
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        tag = (
            "list"
            if isinstance(value, list)
            else "tuple"
            if isinstance(value, tuple)
            else "frozenset"
            if isinstance(value, frozenset)
            else "set"
        )
        rows = [_legacy_encode(item) for item in value]
        if tag in ("set", "frozenset"):
            rows.sort(key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
        return {"@": tag, "v": rows}
    raise TypeError(type(value).__name__)


def _toy_metrics():
    return {
        "levels": {
            "L0": {
                "same_start_failure_count": 0,
                "same_end_failure_count": 0,
                "full_start_failure_count": 0,
                "full_end_failure_count": 0,
                "formal_roots": set(),
            }
        }
    }


def _install_toy_selector(monkeypatch, module, classifier_calls: list[str]) -> None:
    proposal_number = iter(range(1, 1000))
    metrics = _toy_metrics()

    monkeypatch.setattr(module, "_chain_metrics", lambda _levels: metrics)
    monkeypatch.setattr(module, "_chain_signature", lambda _levels: "baseline")
    monkeypatch.setattr(module, "_public_chain_metrics", lambda value: value)
    monkeypatch.setattr(module, "joint_cold_full_selection_allowed", lambda *_args: True)

    def proposals(*_args, **_kwargs):
        serial = next(proposal_number)
        return ([{"prefix": ((serial, serial),), "strategy": "toy"}], {"toy": True})

    monkeypatch.setattr(module, "_proposals_for_state_level", proposals)
    monkeypatch.setattr(
        module,
        "_task_key",
        lambda _state, _number, prefix, _rows: "toy:" + repr(prefix),
    )
    monkeypatch.setattr(
        module,
        "_safe_l0_forced_prefix_endpoint_bound",
        lambda *_args: {
            "pruned_by_safe_l0_endpoint_bound": False,
            "reason": "toy_not_pruned",
        },
    )

    def materialize(_state, *, changed_level, classify_level, **_kwargs):
        classify_level([], symbol="TOY", level_name=f"L{changed_level}")
        return None, {"status": "toy_rejected", "reason": "toy"}

    monkeypatch.setattr(module, "_materialize_suffix", materialize)
    monkeypatch.setattr(
        module,
        "_retain_beam",
        lambda states, **_kwargs: ([states[0]], {"toy": True}),
    )
    monkeypatch.setattr(module, "_final_gate", lambda *_args: {"eligible": False})
    monkeypatch.setattr(module, "_objective_vector", lambda *_args: (0,))

    def classify(_rows, *, level_name, **_kwargs):
        classifier_calls.append(level_name)
        return {"payload": {}}

    module._toy_classifier = classify


def _run_toy_r2(module, classify_level, *, soft_budget: float):
    baseline = [{"payload": {"rules": {"endpoint_policy": "legacy_compatible"}}}]
    return module.select_joint_full_history_chain(
        [{"idx": 0}],
        baseline,
        {},
        symbol="TOY",
        target_level=4,
        classify_level=classify_level,
        max_materializations=64,
        soft_time_budget_seconds=soft_budget,
    )


def test_completed_work_survives_budget_expiry_and_fresh_slice_replays(tmp_path):
    root = tmp_path / "completed"
    calls = []

    with pytest.raises(RuntimeBudgetIncomplete) as caught:
        with use_search_runtime(**_runtime_kwargs(root)) as runtime:
            def compute():
                calls.append("computed")
                runtime.deadline = runtime.started
                return {"answer": (1, 2, 3)}

            runtime_cached("proof", {"edge": (1, 3)}, compute)

    assert caught.value.search_status == "incomplete"
    assert caught.value.resumable is True
    assert calls == ["computed"]

    with use_search_runtime(**_runtime_kwargs(root)) as resumed:
        replayed = runtime_cached(
            "proof",
            {"edge": (1, 3)},
            lambda: pytest.fail("completed checkpoint work was recomputed"),
        )

    assert replayed == {"answer": (1, 2, 3)}
    assert resumed.hits == 1
    assert resumed.misses == 0


def test_checkpoint_identity_binds_input_rule_and_scope(tmp_path):
    root = tmp_path / "identity"
    calls = []

    variants = [
        {},
        {"input_rows": [{"idx": 2, "p1": 1.0, "p2": 2.0}]},
        {"algorithm_revision": "v53-other-rule"},
        {"scope_binding": {"level": "L0", "scope_revision": "scope-b"}},
    ]
    identities = []
    for position, overrides in enumerate(variants):
        with use_search_runtime(**_runtime_kwargs(root, **overrides)) as runtime:
            identities.append(runtime.identity)
            value = runtime_cached(
                "proof",
                {"edge": (1, 3)},
                lambda position=position: calls.append(position) or position,
            )
        assert value == position

    assert len(set(identities)) == 4
    assert calls == [0, 1, 2, 3]
    assert runtime.binding["checkpoint_codec"] == "typed_json_v2_plain_ordered_str_maps"
    assert SearchRuntime(**_runtime_kwargs(None, checkpoint_root=None)).identity == identities[0]


def test_binding_and_completed_work_tampering_are_rejected(tmp_path):
    binding_root = tmp_path / "binding-tamper"
    runtime = SearchRuntime(**_runtime_kwargs(binding_root))
    binding_path = runtime.directory / "binding.json.gz"
    binding = runtime_module._decode(_read_gzip_json(binding_path))
    binding["scope"]["scope_revision"] = "forged"
    _write_gzip_json(binding_path, runtime_module._encode(binding))
    with pytest.raises(RuntimeError, match="search_checkpoint_identity_mismatch"):
        SearchRuntime(**_runtime_kwargs(binding_root))

    work_root = tmp_path / "work-tamper"
    with use_search_runtime(**_runtime_kwargs(work_root)) as completed:
        assert runtime_cached("proof", {"edge": (1, 3)}, lambda: {"legal": True}) == {
            "legal": True
        }
    work_path = next((completed.directory / "work").glob("*.json.gz"))
    record = _read_gzip_json(work_path)
    record["payload"] = runtime_module._encode({"legal": False})
    _write_gzip_json(work_path, record)

    with pytest.raises(RuntimeError, match="search_checkpoint_work_binding_invalid"):
        with use_search_runtime(**_runtime_kwargs(work_root)):
            runtime_cached("proof", {"edge": (1, 3)}, lambda: pytest.fail("recomputed"))


def test_typed_checkpoint_codec_roundtrips_supported_types_exactly():
    incumbent_state = r2._State(
        state_id="r2",
        levels=[{"edge": (1, 2)}],
        frontiers={"L0": {"roots": frozenset({1, 2})}},
        overrides={0: ((1, 2),)},
        metrics={"counts": Counter({1: 3})},
        lineage=[{"seen": {2, 3}}],
        is_baseline=True,
    )
    repair_state = r3._State(
        state_id="r3",
        levels=[{"edge": (3, 4)}],
        frontiers={"L1": {"roots": frozenset({3, 4})}},
        overrides={1: ((3, 4),)},
        metrics={"counts": Counter({2: 5})},
        lineage=[{"seen": {4, 5}}],
        is_baseline=False,
    )
    original = {
        7: "integer-key",
        "1": "string-key",
        "negative_zero": -0.0,
        "tuple": (1, "x"),
        "set": {1, 2},
        "frozenset": frozenset({3, 4}),
        "counter": Counter({1: 2, 3: 4}),
        "reserved_tag_mapping": {"@": "user-data", "v": {"plain": 1}},
        "plain_mapping": {"first": 1, "second": {"nested": 2}},
        "states": (incumbent_state, repair_state),
    }

    encoded = runtime_module._encode(original)
    decoded = runtime_module._decode(encoded)

    assert decoded == original
    assert decoded["negative_zero"].hex() == "-0x0.0p+0"
    assert type(decoded["tuple"]) is tuple
    assert type(decoded["set"]) is set
    assert type(decoded["frozenset"]) is frozenset
    assert type(decoded["counter"]) is Counter
    assert type(decoded["states"][0]) is r2._State
    assert type(decoded["states"][1]) is r3._State
    assert _legacy_encode(decoded) == _legacy_encode(original)
    assert runtime_module._encode(original["plain_mapping"]) == {
        "first": 1,
        "second": {"nested": 2},
    }
    assert runtime_module._encode(original["reserved_tag_mapping"])["@"] == "dict"
    with pytest.raises(ValueError, match="search_checkpoint_unknown_record_type"):
        runtime_module._decode({"@": "unknown", "v": []})


def test_checkpoint_digests_preserve_mapping_iteration_order():
    left = {"first": 1, "second": 2}
    right = {"second": 2, "first": 1}

    assert left == right
    assert runtime_module._digest(left) != runtime_module._digest(right)
    assert runtime_module._encoded_digest(left) != runtime_module._encoded_digest(right)


def test_checkpointed_classifier_replays_frontier_but_not_across_prefixes(tmp_path):
    root = tmp_path / "classifier"
    rows = [{"idx": 1, "p1": 1.0, "p2": 2.0}]
    calls = []

    @checkpointed_classifier
    def classify(_rows, *, symbol, level_name):
        prefix = capture.active_completion_selection_prefix(level_name)
        calls.append((symbol, level_name, prefix))
        capture.emit_completion_frontier(
            level_name, {"selected_prefix": prefix, "source": "classifier"}
        )
        return {"selected_prefix": prefix}

    def one_slice(prefix):
        sink = {}
        with use_search_runtime(**_runtime_kwargs(root, input_rows=rows)):
            with capture.capture_completion_frontier("L0", sink):
                with capture.use_completion_selection_prefix("L0", prefix):
                    entry = classify(rows, symbol="TOY", level_name="L0")
        return entry, sink

    first_entry, first_frontier = one_slice(((1, 2),))
    replay_entry, replay_frontier = one_slice(((1, 2),))
    different_entry, different_frontier = one_slice(((1, 3),))

    assert first_entry == replay_entry == {"selected_prefix": ((1, 2),)}
    assert first_frontier == replay_frontier == {
        "selected_prefix": ((1, 2),),
        "source": "classifier",
    }
    assert different_entry == {"selected_prefix": ((1, 3),)}
    assert different_frontier["selected_prefix"] == ((1, 3),)
    assert calls == [
        ("TOY", "L0", ((1, 2),)),
        ("TOY", "L0", ((1, 3),)),
    ]


def test_expired_runtime_budget_stops_selector_before_classifier(
    tmp_path, monkeypatch
):
    calls: list[str] = []
    _install_toy_selector(monkeypatch, r2, calls)
    now = [0.0]
    monkeypatch.setattr(runtime_module, "monotonic", lambda: now[0])

    with pytest.raises(RuntimeBudgetIncomplete) as caught:
        with use_search_runtime(
            **_runtime_kwargs(tmp_path / "hard-budget", budget_seconds=1.0)
        ):
            now[0] = 2.0
            _run_toy_r2(r2, r2._toy_classifier, soft_budget=100.0)

    assert caught.value.failure_class == "timeout_or_budget"
    assert caught.value.search_status == "incomplete"
    assert calls == []


def test_non_runtime_callers_keep_existing_soft_budget_policy(monkeypatch):
    calls = []
    _install_toy_selector(monkeypatch, r2, calls)
    clock = iter([0.0, *([2.0] * 200)])
    monkeypatch.setattr(r2, 'monotonic', lambda: next(clock))
    result = _run_toy_r2(r2, r2._toy_classifier, soft_budget=1.0)
    assert calls == ['L1', 'L2', 'L3', 'L0', 'L1', 'L2', 'L3']
    assert result['report']['total_evaluated'] == 7


def test_soft_budget_is_incomplete_and_cannot_be_published_as_legal_failure(
    tmp_path, monkeypatch
):
    calls: list[str] = []
    published = []
    _install_toy_selector(monkeypatch, r2, calls)
    selector_now = iter([0.0, *([2.0] * 200)])
    monkeypatch.setattr(r2, "monotonic", lambda: next(selector_now))

    with pytest.raises(RuntimeBudgetIncomplete) as caught:
        with use_search_runtime(**_runtime_kwargs(tmp_path / "soft-budget")):
            result = _run_toy_r2(r2, r2._toy_classifier, soft_budget=1.0)
            published.append(result)

    assert caught.value.reason == "selector_soft_budget_exhausted"
    assert caught.value.failure_class == "timeout_or_budget"
    assert caught.value.search_status == "incomplete"
    assert published == []
    assert calls == []


def test_base64url_storage_keys_keep_deep_windows_checkpoint_path_usable(tmp_path):
    # Hold the eventual checkpoint root near 146 characters.  With the old two
    # 64-hex storage components the work record is well beyond MAX_PATH; the
    # lossless 43-character base64url components keep both record and atomic
    # temporary name below the boundary on default Windows Python builds.
    target_root_length = 180
    padding = max(1, target_root_length - len(str(tmp_path)) - 1)
    root = tmp_path / ("d" * padding)
    legacy_work = root / ("a" * 64) / "work" / (("b" * 64) + ".json.gz")
    assert len(str(legacy_work)) >= 280

    with use_search_runtime(**_runtime_kwargs(root)) as runtime:
        assert runtime_cached("deep-path", {"edge": (1, 3)}, lambda: {"ok": True}) == {
            "ok": True
        }

    work_path = next((runtime.directory / "work").glob("*.json.gz"))
    temporary_length = len(str(work_path)) + len(f".{os.getpid()}.tmp")
    if os.name == 'nt':
        assert str(work_path).startswith('\\\\?\\')
        assert len(str(work_path)) > 260
        assert temporary_length > 260
    assert len(runtime.directory.name) == 43
    assert len(work_path.stem.removesuffix(".json")) == 43
    assert work_path.is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length path regression")
@pytest.mark.parametrize("extended_root", [False, True])
def test_checkpoint_normalizes_parent_components_before_windows_prefix(tmp_path, extended_root):
    # The production output_dir is ../artifacts/mt5_sync_v24, joined to rust_core.
    root = tmp_path / "rust_core" / ".." / "artifacts" / "mt5_sync_v24" / "_sidepath_search_checkpoints"
    if extended_root:
        root = Path("\\\\?\\" + str(root))
    calls = []
    with use_search_runtime(**_runtime_kwargs(root)) as first:
        result = runtime_cached("path-regression", {"edge": (1, 3)}, lambda: calls.append(1) or {"ok": True})
        first.save_cursor("path-cursor", {"level": "L0"}, {"next": 2})
    with use_search_runtime(**_runtime_kwargs(root)) as resumed:
        replay = runtime_cached("path-regression", {"edge": (1, 3)}, lambda: pytest.fail("completed work recomputed"))
        assert resumed.load_cursor("path-cursor", {"level": "L0"}) == {"next": 2}
    assert result == replay == {"ok": True}
    assert calls == [1]
    assert ".." not in first.directory.parts
    assert first.directory == resumed.directory
    assert runtime_module.validated_checkpoint_directory(root, first.identity) == first.directory


def test_dfs_elapsed_only_cursor_update_does_not_advance_generation(tmp_path):
    identity = {"focus": [1, 3], "proof_mode": "full_source"}
    payload = {
        "schema_version": "real_endpoint_local_dfs_cursor_v1",
        "stack": [{"cursor": 2, "next_edge_index": 1, "entered": True}],
        "path": [{"start_seg_idx": 1, "end_seg_idx": 1, "direction": "up"}],
        "paths": [],
        "nodes": 2,
        "truncated": False,
        "done": False,
        "dfs_elapsed_seconds": 1.25,
    }

    with use_search_runtime(**_runtime_kwargs(tmp_path / "cursor-generation")) as runtime:
        runtime.save_cursor("endpoint_local_dfs_v1", identity, payload)
        generation = runtime.cursor_generation
        runtime.save_cursor(
            "endpoint_local_dfs_v1",
            identity,
            {**payload, "dfs_elapsed_seconds": 9.5},
        )
        loaded = runtime.load_cursor("endpoint_local_dfs_v1", identity)

    assert generation > 0
    assert runtime.cursor_generation == generation
    assert loaded["dfs_elapsed_seconds"] == 9.5
