"""One candidate, three independent audit requests and one bounded evidence record.

A full *independent* L0 audit must first reject every walk on its tail gate.
That gate is checked against the complete selected path and never inferred
from a classifier flag. In this narrow case a projector may only demote
the walks. Neither demotion nor its explanatory labels change a single
source, center, certificate, cut, price or rule. No such walk can establish
a successful prior anchor before or after demotion. Reapply the ordered
confirmation predicate to the new flags. All other transitions run in full.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
import marshal

_CURRENT = ContextVar("independent_candidate_projection_delta", default=None)
_LIMIT = 64 * 1024 * 1024
_BODY_LIMIT = 12 * 1024 * 1024
_WINDOW = "tail3_window_diagnostic_contract_invalid"
_WITNESS = "completion_confirmation_evidence_mismatch"
_DEMOTED = "unconfirmed_unit_must_not_be_a_completed_walk"
_MARKS = (
    "recursive_projection_blocked", "recursive_projection_block_reason",
    "recursive_projection_block_side", "recursive_projection_block_issue_types",
)


def check_confirmation(issues, unit):
    if unit.get("is_sure") is False:
        issues.append(_DEMOTED)


def count_issues(rows):
    counts = {}
    for row in rows:
        for issue in row.get("issue_types") or ():
            counts[issue] = counts.get(issue, 0) + 1
    return counts


@contextmanager
def candidate_review(prefix):
    from .final_walk_audit import _AUDIT_REPLAY_CACHE
    from .staged_finalization import active_staged_phase
    phase = active_staged_phase()
    cache = _AUDIT_REPLAY_CACHE.get()
    enabled = (prefix and _CURRENT.get() is None and type(cache) is dict
               and cache.get("share_level_preparation") is True
               and phase and phase.get("mode") == "candidate" and phase.get("level") == "L0")
    state = _Review(cache, prefix) if enabled else None
    token = _CURRENT.set(state)
    try:
        yield
    finally:
        if state is not None:
            state.clear()
        _CURRENT.reset(token)


class _Review:
    def __init__(self, owner, prefix):
        self.owner = owner
        self.prefix = prefix
        self.step = 0
        self.bound = None
        self.body = None
        self.payload = None
        self.counters = owner.setdefault("projection_delta_work", {})

    def count(self, name, n=1):
        self.counters[name] = self.counters.get(name, 0) + n

    def clear(self):
        self.owner = self.body = self.bound = self.payload = self.prefix = None

    def stop(self, reason):
        self.count(reason)
        self.clear()

    def bind(self, owner, payload, identity, encode, builder):
        if self.owner is None:
            return
        try:
            self._bind(owner, payload, identity, encode, builder)
        except (TypeError, AttributeError, KeyError, ValueError, IndexError, RecursionError, OverflowError):
            self.stop("unsupported")

    def _bind(self, owner, payload, identity, encode, builder):
        from . import deferred_completion_selection as selection
        from . import l1_window_dependencies as deps
        from . import l0_whole_priority as whole
        from . import postfilter_recursive as post
        from . import final_walk_audit as audit
        from .earlier_extreme_boundary import verified_earlier_extreme_anchors
        from .local_window_rebuild import active_candidate_window
        from .search_runtime import current_search_runtime
        from .staged_finalization import active_staged_phase
        from .v26_tail_scope import tail_scope_memo_binding
        if owner is not self.owner or self.step >= 3 or self.payload is not None or encode is None:
            return self.stop("scope")
        view = identity[4]
        level, version, rules, sources, units, anchor, tail = view[:7]
        phase = active_staged_phase()
        # The outer selection prefix/capture is present during classification
        # only. Native audit replay explicitly suspends it. All three calls
        # must carry the *same resolved prefix* in the bound tail diagnostics.
        overrides = selection._SELECTION_PREFIXES.get()
        sinks = selection._CAPTURE_SINKS.get()
        if (level != "L0" or version != whole.V70_RULE_VERSION
                or payload.get("base_level") != level or type(payload.get("final_units")) is not list
                or payload.get("formal_extreme_pending") or payload.get("formal_extreme_pending_audit")
                or type(payload.get("experimental_pending_reverse_no_extreme_enabled")) is not bool
                or (tail.get("scope_evidence") or {}).get("cold_full_initialization") is not True
                or tail.get("deferred_completion_selection_applied") is not True
                or tuple(map(tuple, tail["deferred_completion_selection_prefix"])) != self.prefix
                or not phase or phase["mode"] != "candidate" or phase["level"] != level
                or overrides != ({level: self.prefix} if self.step < 2 else {})
                or (sinks and (self.step >= 2 or set(sinks) != {level} or type(sinks[level]) is not dict))
                or post._SUFFIX_EXECUTION_SINK.get() is None
                or current_search_runtime() is not None or deps.active_l1_role_bank() is not None
                or verified_earlier_extreme_anchors() or not sources or len(units) < 3
                or units[0].get("unit_type") != "historical_prefix_residual"
                or units[-1].get("unit_type") != "boundary_pending"):
            return self.stop("scope")
        original = []
        for i, unit in enumerate(units):
            if (type(unit.get("final_unit_id")) is not int or unit["final_unit_id"] != i
                    or unit.get("fixed") or unit.get("frozen")):
                return self.stop("ordinal")
            if i == 0 or i == len(units) - 1:
                original.append(unit)
                continue
            if unit.get("unit_type") != "walk":
                return self.stop("shape")
            if self.step == 0:
                if unit.get("is_sure") is not True or any(k in unit for k in _MARKS):
                    return self.stop("original")
                original.append(unit)
            else:
                if (unit.get("is_sure") is not False or unit.get(_MARKS[0]) is not True
                        or unit.get(_MARKS[1]) != "final_walk_audit_failed"
                        or unit.get(_MARKS[2]) != "middle" or type(unit.get(_MARKS[3])) is not list
                        or any(type(x) is not str for x in unit[_MARKS[3]])):
                    return self.stop("demotion")
                item = unit.copy()
                item["is_sure"] = True
                for name in _MARKS:
                    del item[name]
                original.append(item)
        # The source view here is independently validated by the existing
        # receipt gate. Rebind the complete typed inputs, including nested
        # declarations, every other unit, diagnostics and runtime context.
        value = (identity[:4], (*view[:4], original, *view[5:]), identity[5:],
                 payload["whole_priority_diagnostics"], asdict(audit.resolve_endpoint_rule_profile("legacy_compatible")),
                 phase, tail_scope_memo_binding(), active_candidate_window(),
                 tuple(sorted(deps.active_l1_edit_roots())), whole.EPSILON)
        key = encode(value, _LIMIT)
        if key is None:
            return self.stop("unsupported")
        if not self.step:
            self.bound = key, builder, builder.__code__, encode
        elif (self.body is None or key != self.bound[0] or builder is not self.bound[1]
              or builder.__code__ is not self.bound[2] or encode is not self.bound[3]):
            return self.stop("changed")
        self.payload = payload
        self.step += 1

    def remember(self, payload, result):
        if self.owner is None or self.payload is not payload:
            return
        self.payload = None
        if self.step != 1:
            return self.stop("fallback")
        rows = result["unit_audits"]
        if (len(rows) != len(payload["final_units"])
                or any(row["final_unit_id"] != i for i, row in enumerate(rows))
                or any(row["status"] != "fail" or row.get("structure_violations")
                       or row["issue_types"] not in ([_WINDOW], [_WINDOW, _WITNESS])
                       for row in rows[1:-1])):
            return self.stop("failure_shape")
        try:
            data = marshal.dumps({k: v for k, v in result.items() if k != "segments"}, 4)
        except (ValueError, TypeError, OverflowError, RecursionError):
            return self.stop("unsupported_result")
        if len(data) > _BODY_LIMIT or len(data) + len(self.bound[0]) > _LIMIT:
            return self.stop("capacity")
        self.body = data
        self.count("sealed")
        self.counters["peak_stored"] = max(self.counters.get("peak_stored", 0), len(data) + len(self.bound[0]))

    def recheck(self, payload, reported_segments):
        if self.payload is not payload or self.step not in (2, 3) or self.body is None:
            return None
        self.payload = None
        try:
            result = marshal.loads(self.body)
        except (ValueError, TypeError, EOFError):
            return self.stop("unreadable")
        rows = result["unit_audits"]
        units = payload["final_units"]
        for i in range(1, len(rows) - 1):
            row, unit = rows[i], units[i]
            # The only supported initial issue before the confirmation gate
            # is the independently established global window failure. The
            # optional witness mismatch follows the gate. Both stay intact.
            before = row["issue_types"]
            issues = before[:1]
            check_confirmation(issues, unit)
            issues.extend(before[1:])
            labels = before if self.step == 2 else sorted(set(issues))
            if unit[_MARKS[3]] != labels:
                return self.stop("labels")
            row["issue_types"] = issues
        result["issue_counts"] = count_issues(rows)
        result["segments"] = reported_segments
        self.count("rechecks")
        self.count("walks", len(rows) - 2)
        if self.step == 3:
            self.clear()
        return result
