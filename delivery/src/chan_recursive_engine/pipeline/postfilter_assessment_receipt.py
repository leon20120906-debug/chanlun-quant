"""One-use receipt for an unchanged L0 entry in its immediate repair call.

This is not an audit-result cache.  The postfilter must execute the first
independent assessment itself.  A receipt exists only when the complete typed
entry and its effective context are unchanged across that execution, and it
can be consumed only once by the following same-source rebuild assessment.
"""
from __future__ import annotations

from dataclasses import asdict
import marshal

try:
    from ._candidate_binding import encode as _candidate_encode
except ImportError:
    _candidate_encode = None
from math import isfinite
from types import FunctionType
from typing import Any


_MAX_ENTRY_BYTES = 128 * 1024 * 1024
_MAX_RESULT_BYTES = 4 * 1024 * 1024
_MAX_DEPTH = 96
_RECEIPT_ISFINITE = isfinite


def _plain(value: Any, depth: int = 0) -> bool:
    # This memo lives only for one validation. Keep strong references and the
    # deepest successful entry depth: a later shallower alias has at least as
    # much remaining depth, whereas a deeper alias must be checked again.
    checked: dict[int, tuple[Any, int]] = {}
    active: set[int] = set()
    scalars = (type(None), bool, int, str, bytes)

    def visit(current: Any, current_depth: int) -> bool:
        if current_depth > _MAX_DEPTH:
            return False
        kind = type(current)
        if kind in scalars:
            return True
        if kind is float:
            return isfinite(current)
        if kind not in (dict, list, tuple):
            return False
        identity = id(current)
        if identity in active:
            return False
        prior = checked.get(identity)
        if prior is not None and prior[0] is current and current_depth <= prior[1]:
            return True
        # Every child, including a scalar key, consumes a depth step. Empty
        # builtin containers at depth 96 are valid; nonempty ones are not.
        if current_depth == _MAX_DEPTH and current:
            return False
        active.add(identity)
        try:
            next_depth = current_depth + 1
            if kind is dict:
                for key, child in current.items():
                    if type(key) is not str and not visit(key, next_depth):
                        return False
                    child_kind = type(child)
                    if child_kind in scalars:
                        continue
                    if child_kind is float:
                        if not isfinite(child):
                            return False
                    elif not visit(child, next_depth):
                        return False
            else:
                for child in current:
                    child_kind = type(child)
                    if child_kind in scalars:
                        continue
                    if child_kind is float:
                        if not isfinite(child):
                            return False
                    elif not visit(child, next_depth):
                        return False
            # A bounded memo reduces alias rechecks without making very large
            # mostly-unique payloads retain an unbounded second object index.
            if len(checked) < 65_536 or prior is not None:
                checked[identity] = (current, current_depth)
            return True
        finally:
            active.remove(identity)

    return visit(value, depth)


def _encoded(value: Any, limit: int) -> bytes | None:
    try:
        if not _plain(value):
            return None
        # Version 2 retains builtin types and insertion/sequence order while
        # ignoring incidental object aliasing. No payload fields are removed.
        encoded = marshal.dumps(value, 2)
        return encoded if len(encoded) <= limit else None
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None


class _Binding:
    __slots__ = ("entry", "context", "owners", "functions")

    def __init__(self, entry, context, owners, functions):
        self.entry = entry
        self.context = context
        # Strong references prevent object-id recycling from joining scopes.
        self.owners = owners
        self.functions = functions

    def matches(self, other: _Binding | None) -> bool:
        return bool(
            other is not None
            and self.entry == other.entry and self.context == other.context
            and len(self.owners) == len(other.owners)
            and all(a is b for a, b in zip(self.owners, other.owners))
            and len(self.functions) == len(other.functions)
            and all(a is b for a, b in zip(self.functions, other.functions))
        )


def _binding(entry: Any) -> _Binding | None:
    from . import confirmed_reverse_bsp_boundary as reverse
    from . import deferred_completion_selection as selection
    from . import final_walk_audit as audit
    from . import l0_rule_policy as policy
    from . import l0_whole_priority as whole
    from . import l1_window_dependencies as dependencies
    from . import local_window_rebuild as window
    from . import postfilter_recursive as postfilter
    from . import real_endpoint_selection as endpoints
    from . import same_level_recursive as recursive
    from . import search_runtime as search
    from . import seeded_candidate_rebuild as seeded
    from . import staged_dependencies as staged
    from . import staged_finalization as phases
    from . import v26_tail_scope as tail

    resolve_endpoint_rule_profile = policy.resolve_endpoint_rule_profile
    functions = (
        postfilter._entry_assessment,
        postfilter.audit_final_same_level_walks,
        audit.audit_final_same_level_walks,
        audit._compute_final_same_level_walks_audit,
        postfilter.prove_entry_completed_endpoints,
        endpoints.prove_entry_completed_endpoints,
        endpoints.prove_edge_real_endpoints,
        whole.rule_configuration,
        whole.selected_l0_ruleset,
        whole.selected_endpoint_policy,
        resolve_endpoint_rule_profile,
        audit.resolve_endpoint_rule_profile,
    )
    modules = (
        postfilter.__name__, audit.__name__, audit.__name__, audit.__name__,
        endpoints.__name__, endpoints.__name__, endpoints.__name__,
        whole.__name__, whole.__name__, whole.__name__, policy.__name__, policy.__name__,
    )
    # Eligibility must not invoke a replacement configuration/profile helper
    # before discovering that the current environment is unsupported.
    if any(
        type(function) is not FunctionType or function.__closure__ is not None
        or function.__module__ != module
        for function, module in zip(functions, modules)
    ):
        return None

    # L0's independent audit creates fresh BSP contexts without an external
    # RoleBank/read collector. Upper-level lanes retain their original path.
    if type(entry) is not dict or type(entry.get("payload")) is not dict:
        return None
    payload = entry["payload"]
    if entry.get("level") != "L0" or payload.get("base_level") != "L0":
        return None
    dependency_scope = dependencies._SCOPE.get()
    if dependency_scope is not None and type(dependency_scope) is not dependencies.L1WindowDependencies:
        return None
    audit_bank = (
        dependency_scope.level_banks.get("L0", {}).get("audit")
        if dependency_scope is not None else None
    )
    if (
        audit_bank is not None or dependencies.active_l1_role_bank() is not None
        or search.current_search_runtime() is not None
        or seeded._PASS.get() is not None or seeded._RESUME.get() is not None
        or seeded._RAW_TARGET.get() is not None
        or selection._CAPTURE_SINKS.get()
        or reverse._PREFIX_GRAPH_CACHE.get() is not None
        or reverse._PREFIX_ANCHOR.get() is not None
        or reverse._PREFIX_ALLOW_SINGLE_CENTER_ONE_SIDED_ENDPOINT.get() is not None
    ):
        return None
    configuration = whole.rule_configuration()
    if (
        configuration.get("ruleset") != "ver9"
        or configuration.get("endpoint_policy") != "legacy_compatible"
        or payload.get("rule_version") != whole.RULE_VERSION
    ):
        return None
    scope_binding = tail.tail_scope_memo_binding()
    if not (
        scope_binding[0] is True or scope_binding[1] is True
        or (type(scope_binding[2]) is dict and scope_binding[2].get("rule_change_rebaseline") is True)
    ):
        return None
    edit_roots = dependencies.active_l1_edit_roots()
    if type(edit_roots) is not frozenset or any(type(root) is not int for root in edit_roots):
        return None
    cache = audit._AUDIT_REPLAY_CACHE.get()
    if cache is not None and type(cache) is not dict:
        return None
    # The private signature is compared only, never deserialized. Capture
    # exactly the same complete entry at all three points, including after
    # callbacks. Any unsupported value uses the original typed walk.
    encoded_entry = None
    if _candidate_encode is not None and isfinite is _RECEIPT_ISFINITE:
        encoded_entry = _candidate_encode(entry, _MAX_ENTRY_BYTES)
    if encoded_entry is None:
        encoded_entry = _encoded(entry, _MAX_ENTRY_BYTES)
    if encoded_entry is None:
        return None
    context = _encoded((
        "immediate_l0_assessment_receipt_v1", configuration,
        asdict(resolve_endpoint_rule_profile(whole.selected_endpoint_policy())),
        scope_binding, selection._SELECTION_PREFIXES.get(),
        tuple(sorted(edit_roots)), seeded._CANDIDATE_SCOPE.get(),
        search._SEARCH_SCOPE.get(), phases.active_staged_phase(),
        window.active_candidate_window(),
        recursive._OBSERVATION_INTERNAL_SOURCE_BINDING.get(),
        postfilter._REQUIRED_CONTRACTS, whole.EPSILON, endpoints.EPSILON,
        (cache.get("binding"), cache.get("verified_full_rebaseline"),
         cache.get("share_level_preparation")) if cache is not None else None,
        tuple((function.__defaults__, function.__kwdefaults__) for function in functions),
    ), _MAX_ENTRY_BYTES)
    if context is None:
        return None
    return _Binding(
        encoded_entry, context,
        (cache, dependency_scope, audit_bank, staged.active_staged_dependencies(),
         postfilter.active_postfilter_level_memo(), postfilter._SUFFIX_EXECUTION_SINK.get(),
         window.active_l0_window_rebuild(), endpoints._ENDPOINT_PROOF_INDEX.get()),
        (*functions, *(function.__code__ for function in functions)),
    )


def _safe_binding(entry: Any) -> _Binding | None:
    try:
        return _binding(entry)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        # Speculative eligibility never replaces the original audit's errors.
        return None


class _EntryAssessmentReceipt:
    __slots__ = ("_binding", "_result")

    def __init__(self, binding: _Binding, result: bytes):
        self._binding = binding
        self._result = result

    def consume(self, entry: Any) -> dict[str, Any] | None:
        binding, result = self._binding, self._result
        # Even a miss consumes the receipt. Later alternatives cannot use it.
        self.clear()
        if binding is None or result is None or not binding.matches(_safe_binding(entry)):
            return None
        return marshal.loads(result)

    def clear(self) -> None:
        self._binding = None
        self._result = None


def assess_with_private_receipt(
    entry: Any,
) -> tuple[dict[str, Any], _EntryAssessmentReceipt | None]:
    """Run the actual assessment, then seal only an unchanged failing entry."""
    from .postfilter_recursive import _entry_assessment

    before = _safe_binding(entry)
    result = _entry_assessment(entry)
    if before is None or result.get("hard_clean") is not False:
        return result, None
    after = _safe_binding(entry)
    if not before.matches(after):
        return result, None
    frozen = _encoded(result, _MAX_RESULT_BYTES)
    if frozen is None:
        return result, None
    return result, _EntryAssessmentReceipt(after, frozen)
