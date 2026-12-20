"""Immutable revision evidence for the current local A-share daily run."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from chan_bsp.events import BSP_RULES_REVISION
from chan_recursive_engine._release import EXPECTED_RULE_VERSION, RELEASE_LABEL
from chan_recursive_engine.pipeline import l0_whole_priority
from chan_recursive_engine.pipeline.same_level_delivery import (
    sidepath_algorithm_revision,
    sidepath_rule_revision,
)

from . import l0_signals


SCHEMA_VERSION = "a_share_v40_run_revision_v1"
EXPECTED_RULESET = "ver9"
EXPECTED_ENDPOINT_POLICY = "legacy_compatible"
EXPECTED_INCREMENTAL_SCOPE = "off"
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_REPO_ROOT = Path(__file__).resolve().parents[3]


class RunRevisionMismatch(RuntimeError):
    """The run did not remain on the captured code/config revision."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_paths() -> dict[str, Path]:
    paths = {
        "run_revision": Path(__file__).resolve(),
        "daily_buy_entry": (
            _REPO_ROOT / "scripts" / "a_share" / "run_daily_buy_recommendation.py"
        ).resolve(),
        "daily_scan_entry": (
            _REPO_ROOT / "scripts" / "a_share" / "run_daily_recommendation.py"
        ).resolve(),
        "daily_supervised_entry": (
            _REPO_ROOT / "scripts" / "a_share" / "run_daily_supervised.py"
        ).resolve(),
        "l0_rule": Path(l0_whole_priority.__file__).resolve(),
        "l0_signal_adapter": Path(l0_signals.__file__).resolve(),
        "shared_macd_divergence": (
            _REPO_ROOT
            / "delivery"
            / "src"
            / "chan_recursive_engine"
            / "signals"
            / "macd_divergence.py"
        ).resolve(),
    }
    # The signal adapter calls scanner/native-end/outer-interval helpers that
    # are outside the formal sidepath digest.  Bind the whole scanner package
    # and chan_bsp package so a hot edit cannot evade the run lock merely
    # because it was not listed in l0_signal_revision yet.
    package_roots = {
        "a_share_scanner": Path(__file__).resolve().parent,
        "chan_bsp": Path(l0_signals.first_class.__file__).resolve().parent,
    }
    for prefix, root in package_roots.items():
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts or "tests" in path.parts:
                continue
            key = f"{prefix}/{path.relative_to(root).as_posix()}"
            paths[key] = path.resolve()
    return paths


def _identity_payload(evidence: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: evidence.get(key)
        for key in (
            "schema_version",
            "expected_rule_version",
            "rule_version",
            "ruleset",
            "endpoint_policy",
            "incremental_scope",
            "rule_source_revision",
            "algorithm_revision",
            "l0_signal_revision",
            "bsp_rules_revision",
            "config",
            "source_files",
        )
    }


def _identity_revision(evidence: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        _identity_payload(evidence),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def capture_run_revision(*, config_path: str | Path) -> dict[str, Any]:
    """Capture the current rule, signal adapter, entry code, and config."""
    config = Path(config_path).resolve()
    if not config.is_file():
        raise FileNotFoundError(f"run revision config missing: {config}")
    rule = l0_whole_priority.rule_configuration()
    actual_rule = str(rule.get("rule_version") or "")
    ruleset = str(rule.get("ruleset") or "")
    endpoint_policy = str(rule.get("endpoint_policy") or "")
    incremental_scope = str(os.environ.get("CHAN_INCREMENTAL_SCOPE") or "").strip().lower()
    if actual_rule != EXPECTED_RULE_VERSION:
        raise RunRevisionMismatch(
            f"daily run requires {EXPECTED_RULE_VERSION}, got {actual_rule or '<empty>'}"
        )
    if ruleset != EXPECTED_RULESET or endpoint_policy != EXPECTED_ENDPOINT_POLICY:
        raise RunRevisionMismatch(
            "daily run requires ruleset=ver9 and endpoint_policy=legacy_compatible, "
            f"got ruleset={ruleset or '<empty>'} endpoint_policy={endpoint_policy or '<empty>'}"
        )
    if incremental_scope != EXPECTED_INCREMENTAL_SCOPE:
        raise RunRevisionMismatch(
            "daily run requires CHAN_INCREMENTAL_SCOPE=off, "
            f"got {incremental_scope or '<empty>'}"
        )
    sources = {
        name: {
            "path": str(path),
            "sha256": _sha256_file(path),
            "size": path.stat().st_size,
        }
        for name, path in _source_paths().items()
    }
    evidence: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "captured_at": datetime.now(_SHANGHAI).isoformat(timespec="seconds"),
        "expected_rule_version": EXPECTED_RULE_VERSION,
        "rule_version": actual_rule,
        "ruleset": ruleset,
        "endpoint_policy": endpoint_policy,
        "incremental_scope": incremental_scope,
        "rule_source_revision": sidepath_rule_revision(),
        "algorithm_revision": sidepath_algorithm_revision(),
        "l0_signal_revision": l0_signals.l0_signal_revision(),
        "bsp_rules_revision": BSP_RULES_REVISION,
        "config": {
            "path": str(config),
            "sha256": _sha256_file(config),
            "size": config.stat().st_size,
        },
        "source_files": sources,
    }
    evidence["run_revision_id"] = _identity_revision(evidence)
    return evidence


def load_run_revision_evidence(path: str | Path) -> dict[str, Any]:
    evidence_path = Path(path).resolve()
    payload = json.loads(evidence_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION:
        raise RunRevisionMismatch(f"invalid {RELEASE_LABEL} run revision evidence schema")
    expected_id = _identity_revision(payload)
    if str(payload.get("run_revision_id") or "") != expected_id:
        raise RunRevisionMismatch(f"{RELEASE_LABEL} run revision evidence digest mismatch")
    return dict(payload)


def validate_current_run_revision(
    expected: Mapping[str, Any], *, config_path: str | Path
) -> dict[str, Any]:
    """Fail if source, rule environment, signal code, or config drifted."""
    current = capture_run_revision(config_path=config_path)
    expected_id = str(expected.get("run_revision_id") or "")
    if expected_id != str(current.get("run_revision_id") or ""):
        changed = [
            key
            for key in _identity_payload(current)
            if _identity_payload(expected).get(key) != _identity_payload(current).get(key)
        ]
        raise RunRevisionMismatch(
            f"{RELEASE_LABEL} run revision changed during scan: " + ",".join(changed or ["unknown"])
        )
    return current


def validate_scan_result_revisions(
    result: Mapping[str, Any], expected: Mapping[str, Any]
) -> dict[str, Any]:
    """Require every successful L0 worker to report the captured revisions."""
    rows = result.get("results")
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        raise RunRevisionMismatch("scan result is missing per-stock worker results")
    expected_algorithm = str(expected.get("algorithm_revision") or "")
    expected_signal = str(expected.get("l0_signal_revision") or "")
    checked = 0
    mismatches: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if row.get("ok") is not True:
            failure_code = str(row.get("failure_code") or "").strip().lower()
            reason = str(row.get("reason") or "").strip().lower()
            if (
                failure_code == "run_revision_mismatch"
                or reason.startswith("worker revision mismatch")
                or "missing l0 revision evidence" in reason
            ):
                raise RunRevisionMismatch(
                    "worker revision mismatch was returned as a failed stock: "
                    + json.dumps(
                        {
                            "symbol": str(row.get("symbol") or ""),
                            "failure_code": failure_code,
                            "reason": str(row.get("reason") or ""),
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                )
            continue
        checked += 1
        bundle = row.get("l0_signal_bundle")
        actual_algorithm = (
            str(bundle.get("algorithm_revision") or "")
            if isinstance(bundle, Mapping)
            else ""
        )
        actual_signal = (
            str(bundle.get("signal_revision") or "")
            if isinstance(bundle, Mapping)
            else ""
        )
        worker = row.get("worker_revision")
        worker_matches = bool(
            isinstance(worker, Mapping)
            and str(worker.get("rule_version") or "")
            == str(expected.get("rule_version") or "")
            and str(worker.get("algorithm_revision") or "") == expected_algorithm
            and str(worker.get("l0_signal_revision") or "") == expected_signal
            and str(worker.get("run_revision_id") or "")
            == str(expected.get("run_revision_id") or "")
        )
        if (
            actual_algorithm != expected_algorithm
            or actual_signal != expected_signal
            or not worker_matches
        ):
            mismatches.append(
                {
                    "symbol": str(row.get("symbol") or ""),
                    "algorithm_revision": actual_algorithm,
                    "l0_signal_revision": actual_signal,
                    "worker_revision": json.dumps(
                        dict(worker) if isinstance(worker, Mapping) else {},
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                }
            )
    if checked == 0:
        raise RunRevisionMismatch("no successful worker revision evidence")
    if mismatches:
        sample = mismatches[:5]
        raise RunRevisionMismatch(
            "worker revision mismatch: "
            + json.dumps(sample, ensure_ascii=False, sort_keys=True)
        )
    return {
        "schema_version": "a_share_worker_revision_validation_v1",
        "passed": True,
        "checked_successful_workers": checked,
        "mismatch_count": 0,
        "rule_version": str(expected.get("rule_version") or ""),
        "algorithm_revision": expected_algorithm,
        "l0_signal_revision": expected_signal,
        "run_revision_id": str(expected.get("run_revision_id") or ""),
    }


def worker_revision_expectation(evidence: Mapping[str, Any]) -> dict[str, str]:
    """Return the picklable subset that every process worker must prove."""
    return {
        "rule_version": str(evidence.get("rule_version") or ""),
        "algorithm_revision": str(evidence.get("algorithm_revision") or ""),
        "l0_signal_revision": str(evidence.get("l0_signal_revision") or ""),
        "run_revision_id": str(evidence.get("run_revision_id") or ""),
    }


def validate_worker_analysis_revision(
    analysis: Mapping[str, Any],
    expected: Mapping[str, Any],
    *,
    symbol: str = "",
) -> dict[str, str]:
    """Validate one worker immediately after its official L0 analysis."""
    bundle = analysis.get("l0_signal_bundle")
    if not isinstance(bundle, Mapping):
        raise RunRevisionMismatch(
            f"worker {symbol or '<unknown>'} is missing L0 revision evidence"
        )
    actual_algorithm = str(bundle.get("algorithm_revision") or "")
    actual_signal = str(bundle.get("signal_revision") or "")
    expected_algorithm = str(expected.get("algorithm_revision") or "")
    expected_signal = str(expected.get("l0_signal_revision") or "")
    if actual_algorithm != expected_algorithm or actual_signal != expected_signal:
        raise RunRevisionMismatch(
            "worker revision mismatch: "
            + json.dumps(
                {
                    "symbol": symbol,
                    "algorithm_revision": actual_algorithm,
                    "l0_signal_revision": actual_signal,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    return {
        "rule_version": str(expected.get("rule_version") or ""),
        "algorithm_revision": actual_algorithm,
        "l0_signal_revision": actual_signal,
        "run_revision_id": str(expected.get("run_revision_id") or ""),
    }


__all__ = [
    "EXPECTED_RULE_VERSION",
    "RunRevisionMismatch",
    "capture_run_revision",
    "load_run_revision_evidence",
    "validate_current_run_revision",
    "validate_scan_result_revisions",
    "validate_worker_analysis_revision",
    "worker_revision_expectation",
]
