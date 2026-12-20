"""Outcome-local caches for source-bound authoritative classifier graphs.

Raw candidate graphs retain their original narrow call-shape gate. Prepared
completion stages additionally require an explicit, canonical identity from
the classifier. Audit and bounded diagnostic paths bypass prepared stages.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
import marshal
import math
from time import perf_counter
from types import BuiltinFunctionType, ModuleType
from typing import Any, Callable, Iterator, Mapping, Sequence
import zlib


_KEY_FORMAT = "classifier_candidate_graph_v1"
_PREPARED_KEY_FORMAT = "classifier_prepared_graph_stage_v1"
_MAX_ENTRIES = 8
_MAX_SERIALIZED_BYTES = 64 * 1024 * 1024
_FULL_REBASELINE_MAX_ENTRIES = 24
_FULL_REBASELINE_MAX_SERIALIZED_BYTES = 128 * 1024 * 1024
_DYNAMIC_HEAD_MAX_ENTRIES = 2
_DYNAMIC_HEAD_MAX_SERIALIZED_BYTES = 32 * 1024 * 1024
_DYNAMIC_HEAD_KEY_FORMAT = "v54_dynamic_head_candidate_graph_v1"
_DYNAMIC_HEAD_NAMESPACE = "dynamic_head_graph"


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    value: bytes
    serialized_bytes: int
    build_seconds: float
    namespace: str
    compressed: bool


class _CandidateGraphScope:
    def __init__(
        self,
        *,
        binding: str,
        metadata: Mapping[str, Any],
        _max_entries: int = _MAX_ENTRIES,
        _max_serialized_bytes: int = _MAX_SERIALIZED_BYTES,
    ) -> None:
        self.binding = str(binding)
        self.metadata = deepcopy(dict(metadata))
        self._max_entries = int(_max_entries)
        self._max_serialized_bytes = int(_max_serialized_bytes)
        if self._max_entries <= 0 or self._max_serialized_bytes <= 0:
            raise ValueError("candidate graph cache limits must be positive")
        self.entries: OrderedDict[str, _CacheEntry] = OrderedDict()
        self.bsp_prefix_matches: dict = {}
        self.serialized_bytes = 0
        self.stats = {
            "hits": 0,
            "misses": 0,
            "stores": 0,
            "oversized": 0,
            "bypassed": 0,
            "evictions": 0,
        }
        self.namespace_stats: dict[str, dict[str, int]] = {}

    def _namespace_counter(self, namespace: str) -> dict[str, int]:
        return self.namespace_stats.setdefault(
            str(namespace),
            {
                "hits": 0,
                "misses": 0,
                "stores": 0,
                "oversized": 0,
                "bypassed": 0,
                "evictions": 0,
            },
        )

    def get(self, key: str, *, namespace: str) -> Any | None:
        counter = self._namespace_counter(namespace)
        entry = self.entries.get(key)
        if entry is None:
            self.stats["misses"] += 1
            counter["misses"] += 1
            return None
        self.entries.move_to_end(key)
        self.stats["hits"] += 1
        counter["hits"] += 1
        payload = zlib.decompress(entry.value) if entry.compressed else entry.value
        return marshal.loads(payload)

    def put(
        self,
        key: str,
        value: Any,
        *,
        build_seconds: float,
        namespace: str,
        json_size_check: bool = False,
        compress_value: bool = False,
    ) -> None:
        counter = self._namespace_counter(namespace)
        try:
            stored = marshal.dumps(value, 4)
        except (TypeError, ValueError):
            self.stats["bypassed"] += 1
            counter["bypassed"] += 1
            return
        if compress_value and not json_size_check:
            stored = zlib.compress(stored, level=1)
        size = len(stored)
        if size > self._max_serialized_bytes:
            self.stats["oversized"] += 1
            counter["oversized"] += 1
            return
        prior = self.entries.pop(key, None)
        if prior is not None:
            self.serialized_bytes -= prior.serialized_bytes
        self.entries[key] = _CacheEntry(
            stored,
            size,
            float(build_seconds),
            str(namespace),
            bool(compress_value and not json_size_check),
        )
        self.serialized_bytes += size
        self.stats["stores"] += 1
        counter["stores"] += 1
        while (
            len(self.entries) > self._max_entries
            or self.serialized_bytes > self._max_serialized_bytes
        ):
            # ``min`` is stable, and OrderedDict iteration is LRU-to-MRU, so
            # equal-cost entries retain the original LRU tie-break.
            _old_key, old_entry = min(
                self.entries.items(),
                key=lambda item: item[1].build_seconds,
            )
            del self.entries[_old_key]
            self.serialized_bytes -= old_entry.serialized_bytes
            self.stats["evictions"] += 1
            self._namespace_counter(old_entry.namespace)["evictions"] += 1

    def clear(self) -> None:
        self.entries.clear()
        self.bsp_prefix_matches.clear()
        self.serialized_bytes = 0


_ACTIVE_SCOPE: ContextVar[_CandidateGraphScope | None] = ContextVar(
    "classifier_candidate_graph_cache_scope", default=None
)


class _V54DynamicHeadGraphCache:
    """One verified local-selection cache for dynamic-head raw graphs only."""

    def __init__(self, parent_scope: _CandidateGraphScope) -> None:
        self.parent_scope = parent_scope
        self.binding = parent_scope.binding
        self.metadata = deepcopy(parent_scope.metadata)
        self.scope = _CandidateGraphScope(
            binding=self.binding,
            metadata=self.metadata,
            _max_entries=_DYNAMIC_HEAD_MAX_ENTRIES,
            _max_serialized_bytes=_DYNAMIC_HEAD_MAX_SERIALIZED_BYTES,
        )
        # Strong references make process-local builder identities stable for
        # this cache lifetime and prevent id reuse from aliasing a prior key.
        self.builder_refs: dict[int, Callable[..., Any]] = {}

    def builder_identity(self, builder: Callable[..., Any]) -> dict[str, Any]:
        process_identity = id(builder)
        existing = self.builder_refs.get(process_identity)
        if existing is not None and existing is not builder:
            raise RuntimeError("dynamic-head builder identity collision")
        self.builder_refs[process_identity] = builder
        return {
            "qualified_name": f"{builder.__module__}.{builder.__qualname__}",
            "process_identity": process_identity,
        }

    def clear(self) -> None:
        self.scope.clear()
        self.builder_refs.clear()


_ACTIVE_V54_DYNAMIC_HEAD_CACHE: ContextVar[_V54DynamicHeadGraphCache | None] = (
    ContextVar("v54_dynamic_head_graph_cache", default=None)
)


@contextmanager
def use_classifier_candidate_graph_cache(
    *,
    binding: str,
    metadata: Mapping[str, Any] | None = None,
    verified_full_rebaseline: bool = False,
) -> Iterator[_CandidateGraphScope]:
    """Enable one cache for one explicit scoped-outcome construction."""
    # An authenticated full-history rebuild can have multiple expensive
    # graphs for the same source domain and completion proofs. Keep the
    # exact cache keys and isolate this larger bound to that single outcome.
    scope = _CandidateGraphScope(
        binding=binding,
        metadata=metadata or {},
        _max_entries=(
            _FULL_REBASELINE_MAX_ENTRIES if verified_full_rebaseline else _MAX_ENTRIES
        ),
        _max_serialized_bytes=(
            _FULL_REBASELINE_MAX_SERIALIZED_BYTES
            if verified_full_rebaseline else _MAX_SERIALIZED_BYTES
        ),
    )
    token = _ACTIVE_SCOPE.set(scope)
    try:
        yield scope
    finally:
        scope.clear()
        _ACTIVE_SCOPE.reset(token)


@contextmanager
def use_v54_dynamic_head_graph_cache(
) -> Iterator[_V54DynamicHeadGraphCache | None]:
    """Enable the dedicated cache only inside an existing outcome scope."""
    parent_scope = _ACTIVE_SCOPE.get()
    if parent_scope is None:
        yield None
        return
    owner = _V54DynamicHeadGraphCache(parent_scope)
    token = _ACTIVE_V54_DYNAMIC_HEAD_CACHE.set(owner)
    try:
        yield owner
    finally:
        owner.clear()
        _ACTIVE_V54_DYNAMIC_HEAD_CACHE.reset(token)


def _fast_canonical_digest(value: Any) -> str | None:
    def _norm(v: Any) -> Any:
        t = type(v)
        if v is None or t is bool or t is int or t is str:
            return (t.__name__, v)
        if t is float:
            if not math.isfinite(v):
                raise ValueError("non-finite float")
            return ("float", v)
        if t in (list, tuple):
            return ("seq", tuple(_norm(x) for x in v))
        if isinstance(v, Mapping):
            items = []
            for k, val in v.items():
                if not isinstance(k, (str, int, float, bool)) and k is not None:
                    raise TypeError("non-json key")
                items.append((str(k), _norm(val)))
            items.sort(key=lambda pair: pair[0])
            return ("map", tuple(items))
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            fv = float(v)
            if not math.isfinite(fv):
                raise ValueError("non-finite float")
            return ("num", fv)
        raise TypeError(f"unsupported type: {t}")

    try:
        encoded = marshal.dumps(_norm(value), 4)
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(encoded).hexdigest()


# Inspect the module dict without invoking a custom module __getattr__.
_CACHE_IDENTITY_NATIVE_ISFINITE = (
    math.__dict__.get("isfinite") if type(math) is ModuleType else None
)
if (
    type(_CACHE_IDENTITY_NATIVE_ISFINITE) is not BuiltinFunctionType
    or _CACHE_IDENTITY_NATIVE_ISFINITE.__self__ is not math
    or _CACHE_IDENTITY_NATIVE_ISFINITE.__name__ != "isfinite"
):
    _CACHE_IDENTITY_NATIVE_ISFINITE = None


try:
    from ._candidate_binding import plain as _all_native
except (ImportError, OSError):
    _all_native = None


def _plain_cache_identity(value: Any) -> bool:
    """Limit direct encoding to the legacy digest's exact builtin inputs."""
    isfinite = _CACHE_IDENTITY_NATIVE_ISFINITE
    try:
        # A missing or replaced attribute must only be used in legacy order.
        if (
            isfinite is not None
            and type(math) is ModuleType
            and math.__dict__.get("isfinite") is isfinite
            and ((_all_native is not None and _all_native(value))
                 or _plain_cache_identity_builtins(value, isfinite))
        ):
            return True
    except Exception:
        # Let the legacy traversal determine whether and when to raise.
        pass
    return _plain_cache_identity_legacy(value)


def _plain_cache_identity_builtins(
    value: Any,
    isfinite: Callable[[float], bool],
) -> bool:
    """Validate exact builtins in batches without stacking individual leaves."""
    pending = [(value,)]
    visited: set[int] = set()
    while pending:
        for item in pending.pop():
            kind = type(item)
            if kind is int or kind is str or kind is bool or item is None:
                continue
            if kind is float:
                if not isfinite(item):
                    return False
                continue
            # Identity checks cannot invoke a custom metaclass's comparison.
            if kind is not dict and kind is not list and kind is not tuple:
                return False
            identity = id(item)
            if identity in visited:
                continue
            visited.add(identity)
            if kind is dict:
                for key in item:
                    key_kind = type(key)
                    if (
                        key_kind is str
                        or key_kind is int
                        or key_kind is bool
                        or key is None
                    ):
                        continue
                    if key_kind is not float or not isfinite(key):
                        return False
                pending.append(item.values())
            else:
                pending.append(item)
    return True


def _plain_cache_identity_legacy(value: Any) -> bool:
    """Preserve the original visit and callback order outside the fast path."""
    pending = [value]
    visited = set()
    while pending:
        item = pending.pop()
        kind = type(item)
        if item is None or kind in (bool, int, str):
            continue
        if kind is float:
            if not math.isfinite(item):
                return False
            continue
        if kind not in (dict, list, tuple):
            return False
        identity = id(item)
        if identity in visited:
            continue
        visited.add(identity)
        if kind is dict:
            if any(key is not None and type(key) not in (bool, int, float, str)
                   for key in item):
                return False
            pending.extend(item.keys())
            pending.extend(item.values())
        else:
            pending.extend(item)
    return True


def _request_local_cache_digest(value: Any) -> str | None:
    """Encode complete private keys without constructing a normalized tree.

    Version 2 ignores object sharing while retaining builtin value types.
    Dict order differences may miss; no identity field is removed. Unsupported
    inputs and serialization failures retain the original result or exception.
    The prefixed keys belong only to request-local caches, not public revisions.
    """
    if _plain_cache_identity(value):
        try:
            encoded = marshal.dumps(value, 2)
        except (TypeError, ValueError, OverflowError, RecursionError):
            pass
        else:
            return "typed-marshal-v2:" + hashlib.sha256(encoded).hexdigest()
    return _fast_canonical_digest(value)


def _canonical_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


def _canonical_dynamic_head_row(row: Any) -> bool:
    if not isinstance(row, Mapping):
        return False
    if not all(
        name in row for name in ("idx", "p1", "p2", "low", "high", "is_sure")
    ):
        return False
    if not _canonical_number(row["idx"]) or int(row["idx"]) != row["idx"]:
        return False
    if type(row["is_sure"]) is not bool:
        return False
    if not all(
        _canonical_number(row[name]) for name in ("p1", "p2", "low", "high")
    ):
        return False
    direction = row.get("direction") if "direction" in row else row.get("dir")
    return isinstance(direction, str) and direction.lower() in {"up", "down"}


def _canonical_dynamic_head_rows(rows: Any) -> bool:
    return (
        type(rows) in (list, tuple)
        and all(_canonical_dynamic_head_row(row) for row in rows)
        and len({int(row["idx"]) for row in rows}) == len(rows)
    )


def _dynamic_head_graph_key(
    owner: _V54DynamicHeadGraphCache,
    builder: Callable[..., Any],
    rows: Sequence[Mapping[str, Any]],
    kwargs: Mapping[str, Any],
) -> str | None:
    from .l0_rule_policy import ResolvedEndpointRuleProfile, resolve_endpoint_rule_profile
    from .l0_third_bsp import L0ThirdBspContext
    from . import l0_whole_priority as whole_priority

    expected_shape = frozenset(
        {"endpoint_policy", "third_bsp_context", "apply_third_bsp_gate"}
    )
    if frozenset(kwargs) != expected_shape:
        return None
    if whole_priority.selected_l0_ruleset() != "ver9":
        return None
    if kwargs.get("endpoint_policy") != "legacy_compatible":
        return None
    if kwargs.get("apply_third_bsp_gate") is not True:
        return None
    if not 128 <= len(rows) <= 65_536 or not _canonical_dynamic_head_rows(rows):
        return None
    third_bsp_context = kwargs.get("third_bsp_context")
    if type(third_bsp_context) is not L0ThirdBspContext:
        return None
    if type(third_bsp_context.protect_origin_prefix) is not bool:
        return None
    if not _canonical_dynamic_head_rows(third_bsp_context.rows):
        return None
    profile = resolve_endpoint_rule_profile(str(kwargs["endpoint_policy"]))
    if type(profile) is not ResolvedEndpointRuleProfile:
        return None
    payload = {
        "key_format": _DYNAMIC_HEAD_KEY_FORMAT,
        "owner_binding": owner.binding,
        "owner_metadata": owner.metadata,
        "builder": owner.builder_identity(builder),
        "rule_version": whole_priority.RULE_VERSION,
        "rule_profile": asdict(profile),
        "call_shape": sorted(kwargs),
        "effective_flags": {
            "endpoint_policy": "legacy_compatible",
            "use_nine_shortcut": True,
            "apply_third_bsp_gate": True,
            "apply_reverse_origin_gate": True,
            "start_offsets": None,
            "end_limits": None,
            "segment_by_idx": None,
            "v28_proof_cache": None,
        },
        "current_rows": list(rows),
        "third_bsp_context": {
            "rows": third_bsp_context.rows,
            "protect_origin_prefix": third_bsp_context.protect_origin_prefix,
        },
    }
    return _request_local_cache_digest(payload)


def _compute_raw_graph(builder, rows, kwargs):
    from .seeded_candidate_rebuild import require_raw_checkpoint

    with require_raw_checkpoint(rows):
        return builder(rows, **kwargs)


def _resume_exact_raw_graph():
    from .seeded_candidate_rebuild import require_checkpoint

    require_checkpoint("raw_graphs_resumed", True)


def build_v54_dynamic_head_candidates(
    builder: Callable[..., tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]],
    rows: Sequence[Mapping[str, Any]],
    **kwargs: Any,
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Reuse only complete dynamic-head graphs in one verified V54 selection."""
    owner = _ACTIVE_V54_DYNAMIC_HEAD_CACHE.get()
    if owner is None or _ACTIVE_SCOPE.get() is not owner.parent_scope:
        return _compute_raw_graph(builder, rows, kwargs)
    scope = owner.scope
    key = _dynamic_head_graph_key(owner, builder, rows, kwargs)
    if key is None:
        scope.stats["bypassed"] += 1
        scope._namespace_counter(_DYNAMIC_HEAD_NAMESPACE)["bypassed"] += 1
        return _compute_raw_graph(builder, rows, kwargs)
    cached = scope.get(key, namespace=_DYNAMIC_HEAD_NAMESPACE)
    if cached is not None:
        _resume_exact_raw_graph()
        return cached
    started = perf_counter()
    result = _compute_raw_graph(builder, rows, kwargs)
    build_seconds = perf_counter() - started
    if not (type(result) is tuple and len(result) == 2):
        scope.stats["bypassed"] += 1
        scope._namespace_counter(_DYNAMIC_HEAD_NAMESPACE)["bypassed"] += 1
        return result
    scope.put(
        key,
        result,
        build_seconds=build_seconds,
        namespace=_DYNAMIC_HEAD_NAMESPACE,
        compress_value=True,
    )
    return result


def v54_dynamic_head_graph_cache_snapshot() -> dict[str, Any]:
    owner = _ACTIVE_V54_DYNAMIC_HEAD_CACHE.get()
    if owner is None or _ACTIVE_SCOPE.get() is not owner.parent_scope:
        return {
            "active": False,
            "entries": 0,
            "serialized_bytes": 0,
            "stats": {},
        }
    scope = owner.scope
    return {
        "active": True,
        "entries": len(scope.entries),
        "serialized_bytes": int(scope.serialized_bytes),
        "stats": deepcopy(scope.stats),
    }


def _cache_key(
    scope: _CandidateGraphScope,
    builder: Callable[..., Any],
    rows: Sequence[Mapping[str, Any]],
    kwargs: Mapping[str, Any],
) -> str | None:
    from .l0_third_bsp import L0ThirdBspContext
    from . import l0_whole_priority as whole_priority

    allowed_shape = frozenset(
        {
            "endpoint_policy",
            "third_bsp_context",
            "apply_third_bsp_gate",
            "_segment_by_idx",
            "_v28_proof_cache",
        }
    )
    allowed_structure_shape = allowed_shape | {"_apply_reverse_origin_gate"}
    if frozenset(kwargs) not in {allowed_shape, allowed_structure_shape}:
        return None
    if kwargs.get("endpoint_policy") != "legacy_compatible":
        return None
    if kwargs.get("apply_third_bsp_gate") is not True:
        return None
    if (
        "_apply_reverse_origin_gate" in kwargs
        and kwargs.get("_apply_reverse_origin_gate") is not False
    ):
        return None
    third_bsp_context = kwargs.get("third_bsp_context")
    proof_cache = kwargs.get("_v28_proof_cache")
    segment_by_idx = kwargs.get("_segment_by_idx")
    if type(third_bsp_context) is not L0ThirdBspContext:
        return None
    if type(proof_cache) is not whole_priority._V28EndpointProofCache:
        return None
    if not isinstance(segment_by_idx, Mapping):
        return None
    if (
        proof_cache.third_bsp_context is not third_bsp_context
        or proof_cache.segment_by_idx is not segment_by_idx
    ):
        return None

    payload = {
        "key_format": _KEY_FORMAT,
        "binding": scope.binding,
        "scope_metadata": scope.metadata,
        "builder": f"{builder.__module__}.{builder.__qualname__}",
        "rule_version": whole_priority.RULE_VERSION,
        "call_shape": sorted(kwargs),
        "flags": {
            "endpoint_policy": kwargs["endpoint_policy"],
            "use_nine_shortcut": True,
            "apply_third_bsp_gate": True,
            "apply_reverse_origin_gate": kwargs.get(
                "_apply_reverse_origin_gate", True
            ),
            "start_offsets": None,
            "end_limits": None,
        },
        "domain_rows": list(rows),
        "third_bsp_context": {
            "rows": third_bsp_context.rows,
            "protect_origin_prefix": third_bsp_context.protect_origin_prefix,
        },
        "segment_by_idx": [
            [key, value] for key, value in segment_by_idx.items()
        ],
        "v28_source_signature": proof_cache.source_signature,
    }
    return _request_local_cache_digest(payload)


def build_classifier_candidates(
    builder: Callable[..., tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]],
    rows: Sequence[Mapping[str, Any]],
    **kwargs: Any,
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Reuse only complete authoritative graphs inside an explicit scope."""
    scope = _ACTIVE_SCOPE.get()
    if scope is None:
        return _compute_raw_graph(builder, rows, kwargs)
    key = _cache_key(scope, builder, rows, kwargs)
    if key is None:
        scope.stats["bypassed"] += 1
        scope._namespace_counter("raw_candidates")["bypassed"] += 1
        return _compute_raw_graph(builder, rows, kwargs)
    cached = scope.get(key, namespace="raw_candidates")
    if cached is not None:
        _resume_exact_raw_graph()
        return cached
    build_started = perf_counter()
    result = _compute_raw_graph(builder, rows, kwargs)
    build_seconds = perf_counter() - build_started
    scope.put(
        key,
        result,
        build_seconds=build_seconds,
        namespace="raw_candidates",
        json_size_check=True,
    )
    return result


def cached_prepared_graph_stage(
    namespace: str,
    identity: Mapping[str, Any],
    compute: Callable[[], Any],
    *,
    enabled: bool = True,
) -> Any:
    """Cache one fully bound pure graph stage inside the active outcome only."""
    scope = _ACTIVE_SCOPE.get()
    if scope is None or not enabled:
        return compute()
    payload = {
        "key_format": _PREPARED_KEY_FORMAT,
        "binding": scope.binding,
        "scope_metadata": scope.metadata,
        "namespace": str(namespace),
        "identity": identity,
    }
    key = _request_local_cache_digest(payload)
    if key is None:
        scope.stats["bypassed"] += 1
        scope._namespace_counter(namespace)["bypassed"] += 1
        return compute()
    cached = scope.get(key, namespace=namespace)
    if cached is not None:
        return cached
    build_started = perf_counter()
    result = compute()
    scope.put(
        key,
        result,
        build_seconds=perf_counter() - build_started,
        namespace=namespace,
        compress_value=True,
    )
    return result


def classifier_candidate_graph_cache_snapshot() -> dict[str, Any]:
    """Return counters for the active outcome-local cache without exposing it."""
    scope = _ACTIVE_SCOPE.get()
    if scope is None:
        return {
            "active": False,
            "binding": "",
            "entries": 0,
            "serialized_bytes": 0,
            "stats": {},
        }
    snapshot = {
        "active": True,
        "binding": scope.binding,
        "entries": len(scope.entries),
        "serialized_bytes": int(scope.serialized_bytes),
        "stats": deepcopy(scope.stats),
        "namespace_stats": deepcopy(scope.namespace_stats),
    }
    owner = _ACTIVE_V54_DYNAMIC_HEAD_CACHE.get()
    if owner is not None and scope is owner.parent_scope:
        snapshot["dynamic_head_graph_cache"] = (
            v54_dynamic_head_graph_cache_snapshot()
        )
    return snapshot


def classifier_candidate_graph_cache_active() -> bool:
    """Return whether an outcome-local cache scope is active."""
    return _ACTIVE_SCOPE.get() is not None


def classifier_bsp_prefix_matches() -> dict | None:
    scope = _ACTIVE_SCOPE.get()
    return scope.bsp_prefix_matches if scope is not None else None


__all__ = [
    "build_classifier_candidates",
    "build_v54_dynamic_head_candidates",
    "cached_prepared_graph_stage",
    "classifier_candidate_graph_cache_active",
    "classifier_candidate_graph_cache_snapshot",
    "use_classifier_candidate_graph_cache",
    "use_v54_dynamic_head_graph_cache",
    "v54_dynamic_head_graph_cache_snapshot",
]
