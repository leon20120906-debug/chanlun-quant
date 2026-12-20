"""Chronological R4F. Keep the locked prefix outside every later decision."""
import hashlib
import json
import time
from collections import Counter

from .evidence import (
    ONE, Graph, L0ThirdBspContext, base, channel, checked_source_rows,
    completion_available_frontier, geometry,
)
from .solve71 import (
    CENTER_EXIT_BRIDGE, adjacent, decide, guarded_freeze_boundary_witness,
    ordinary_terminal_has_unresolved_family, preview_turns,
)


def normalize(rows):
    checked_source_rows(rows)
    rows = base.normalize_source(rows)
    sure = [row for row in rows if row["is_sure"]]
    if sure and len(sure) != 1 + sure[-1]["idx"] - sure[0]["idx"]:
        raise ValueError("Unconfirmed gap inside confirmed sources")
    if any(a["t2"] != b["t1"] for a, b in zip(rows, rows[1:])):
        raise ValueError("Time discontinuity")
    return sure


def _head(rows):
    ctx = L0ThirdBspContext(rows, protect_origin_prefix=True)
    raw, _ = base.build_candidates(rows, third_bsp_context=ctx, _apply_reverse_origin_gate=False)
    off, _, facts = base._select_left_extreme_anchor(rows, raw)
    return None if facts["status"].startswith("no_") else off


def _guard(graph, winner, moves, now, counts):
    """Trim an unstable suffix without separating a bridge from its bound right leg."""
    for keep in range(len(moves), 0, -1):
        a, b, proof = moves[keep - 1]
        if channel(proof) == CENTER_EXIT_BRIDGE or (keep < len(moves) and channel(proof) == ONE):
            continue
        boundary = guarded_freeze_boundary_witness(graph, a, b, now)
        if boundary is not None:
            counts["forced_legal_open"] += 1
            return moves[:keep], boundary
        seam = winner.ends[-1]
        right = any(j == seam and not graph.facts(j, k)[1] for j, k in graph.candidates) and (
            b == seam or (b, winner.ends[keep]) in graph.candidates
        )
        if keep < len(winner.ends) and len(moves) < len(winner.ends):
            right = (b, winner.ends[keep]) in graph.hard
        if right:
            if not ordinary_terminal_has_unresolved_family(graph, winner, moves, keep):
                return moves[:keep], None
            counts["ordinary_tail_family_deferred"] += 1
    return (), None


def _unit(rows, i, j, at, proof):
    a, b = rows[i], rows[j - 1]
    direction = a["direction"]
    if (not all(r["is_sure"] for r in rows[i:j])
            or (b["p2"] - a["p1"]) * (1 if direction == "up" else -1) <= 0):
        raise ValueError("Invalid confirmed source interval")
    event = proof["confirmation_effective_seg_idx"]
    if not b["idx"] <= event <= at or completion_available_frontier(proof) > at:
        raise ValueError("Completion needs an unseen source")
    ds, de, _ = geometry(rows)(i, j)
    return dict(
        lo=a["idx"] - 1, hi=b["idx"], x=a["p1"], y=b["p2"], direction=direction,
        at=at, event=event, read=at, independent=channel(proof) != ONE,
        reason=channel(proof), ds=ds, de=de, source_domain=rows[0]["idx"],
        hash=hashlib.sha256(json.dumps(proof, sort_keys=True, default=str).encode()).hexdigest(),
    )


def _commit(rows, moves, units, boundary, bridges, graph):
    now = rows[-1]["idx"]
    previous = units[-1] if units else None
    batch = []
    for pos, (a, b, proof) in enumerate(moves):
        unit = _unit(rows, a, b, now, proof)
        if pos == 0 and a != 0:
            raise ValueError("Skipped the current origin")
        if previous and (unit["lo"] != previous["hi"] or unit["x"] != previous["y"]
                         or previous["at"] > now or unit["direction"] == previous["direction"]):
            raise ValueError("Discontinuous confirmation or changed anchor")
        if channel(proof) == CENTER_EXIT_BRIDGE:
            if pos + 1 == len(moves):
                raise ValueError("Bridge lacks its committed right leg")
            j, k, right = moves[pos + 1]
            if (j != b or k != proof["bridge_required_next_offset"]
                    or channel(right) != "immediate_strict_reverse"
                    or [rows[j]["idx"], rows[k - 1]["idx"]] != proof["bridge_right_completed"]
                    or list(right["confirmation_root_range"]) != proof["bridge_right_root"]):
                raise ValueError("Bridge must commit with its original independent right leg")
            bridges.append(dict(lo=unit["lo"], hi=unit["hi"], at=now, evidence=proof))
        # Keep the precise candidate and evidence that were visible on this tick.
        candidate = graph.done.get((a, b)) or graph.candidates.get((a, b)) or graph.rawedges[a, b]
        unit["proof"] = proof
        unit["candidate"] = {key: candidate[key] for key in (
            "partition_endpoint_status", "strict_start_endpoint_is_extreme",
            "strict_end_endpoint_is_extreme", "first_segment_spans_full_range",
            "last_segment_spans_full_range", "endpoint_admission_channel",
            "qualified_by_strict_successor", "three_seg_strict_successor_qualification_witness",
        ) if key in candidate}
        unit["roles"] = candidate.get("_r4f_selected_roles") or graph.ctx.select_role_interpretation(
            rows[a:b], apply_bsp_gate=True, preserve_non_extreme_front_members=True,
        )
        batch.append(unit)
        previous = unit
    if boundary is not None:
        if completion_available_frontier(boundary) > now:
            raise ValueError("Future boundary witness")
        batch[-1]["freeze_boundary_witness"] = dict(boundary)
    units.extend(batch)


def _preview(pending, prior, raw_tail):
    turns = [k for k in prior if 0 < k < len(pending)]
    shift = turns[-1] if turns else 0
    turns.extend(shift + k for k in preview_turns(pending[shift:]))
    result = [(pending[0]["idx"] - 1 + i, pending[j - 1]["idx"])
              for i, j in adjacent(tuple(turns))]
    result.extend((row["idx"] - 1, row["idx"]) for row in raw_tail)
    return result


def play_batches(raw, mode, level, deadline, progress, batch_ends, select_head, make_graph, *, locked=()):
    from ..search_runtime import runtime_check
    if mode != "guarded":
        raise ValueError("R4F requires guarded confirmation")
    start, cpu = time.perf_counter(), time.process_time()
    rows = normalize(raw)
    units, gaps, bridges, latency = [], [], [], []
    counts = Counter()
    prior = ()
    head = offset = end = worst = 0
    anchored = False
    status, state = "complete", "initial"
    if locked:
        # Replay the moving tail from the last committed batch. Earlier batches
        # already belong to the receipt-bound prefix, including its read frontier.
        units = list(locked)
        last = units[-1]
        head = units[0]["lo"] + 1 - rows[0]["idx"]
        offset = last["hi"] + 1 - rows[0]["idx"]
        end = last["at"] + 1 - rows[0]["idx"]
        if not 0 <= head < offset <= end <= len(rows):
            raise RuntimeError("r4f_invalid_frozen_frontier")
        if level and end < len(rows) and rows[end - 1]["seen_root"] == rows[end]["seen_root"]:
            raise RuntimeError("r4f_partial_frozen_batch")
        prior = tuple(last["prior_after"])
        anchored = True
        state = last["state_after"]
    for stop in batch_ends(rows):
        if stop <= end:
            continue
        runtime_check("r4f_visible_batch")
        tick = time.perf_counter()
        if deadline and tick - start > deadline:
            status = "budget"
            break
        if stop > end + 1:
            counts["same_root_batch"] += stop - end - 1
        if level and not units:
            # The initial parent head can move only before its first confirmation.
            anchored, offset = False, 0
        visible = rows[offset:stop]
        now = visible[-1]["idx"]
        worst = max(worst, len(visible))
        winner = boundary = None
        moves = ()
        if len(visible) == 1:
            state = "forming"
        else:
            if not anchored:
                off = select_head(visible) if len(visible) >= 3 else None
                if off is None:
                    state = "initial"
                    counts[state] += 1
                    end = stop
                    continue
                if head != off:
                    prior = ()
                anchored = True
                head = offset = off
                visible = rows[offset:stop]
            graph = make_graph(visible, units[-1] if units else None)
            try:
                moves, winner, state = decide(graph, prior, counts)
            except OverflowError as exc:
                if str(exc) != "selection_budget":
                    raise
                status = "budget_paths"
                break
            if moves:
                original = len(moves)
                moves, boundary = _guard(graph, winner, moves, now, counts)
                if len(moves) < original:
                    state = "waiting"
                    counts["seam_wait"] += 1
        end = stop
        counts[state] += 1
        advance = moves[-1][1] if moves else 0
        if moves:
            _commit(visible, moves, units, boundary, bridges, graph)
            offset += advance
        if state in ("blocked", "waiting"):
            if (gaps and gaps[-1][0] == state and gaps[-1][2] == now - 1
                    and gaps[-1][3] == rows[offset]["idx"]):
                gaps[-1][2] = now
            else:
                gaps.append([state, now, now, rows[offset]["idx"]])
        if winner is not None:
            prior = tuple(t - advance for t in winner.ends[len(moves):])
        if moves:
            units[-1]["prior_after"] = list(prior)
            units[-1]["state_after"] = state
        # Never inspect unread rows to decide whether to stop at a blocked origin.
        if not moves and len(visible) >= 128 and not level:
            status = "budget_unresolved"
            break
        latency.append(time.perf_counter() - tick)
        if progress and end % 100 == 0:
            progress(end, offset, len(units), round(time.perf_counter() - start, 3))

    tail = [r for r in raw if rows and r["idx"] > rows[-1]["idx"]]
    if not rows:
        status = "empty" if not raw else "insufficient_confirmed_input"
    preview = []
    if status == "complete" and state != "blocked":
        preview = _preview(rows[offset:end], prior, tail)
    return dict(
        level=level, mode=mode, status=status, seconds=round(time.perf_counter() - start, 6),
        cpu=round(time.process_time() - cpu, 6), calls=end, source_count=len(rows),
        physical_count=len(raw), unconfirmed_trailing=len(tail),
        unconfirmed_head=len(raw) - len(tail) - len(rows), max_tail=worst,
        start=rows[0]["idx"] if rows else None, head_excluded=head,
        until=rows[end - 1]["idx"] if end else None, frozen=units[-1]["hi"] if units else 0,
        preview=preview, tail_status=state, units=units, gaps=gaps, counts=dict(counts),
        bridges=bridges, ms95=round(1000 * sorted(latency)[int(len(latency) * .95)], 4) if latency else 0,
    )


def play(raw, mode="guarded", level=0, deadline=0, progress=None):
    if level != 0:
        raise ValueError("Parent layers must use layers71.play")
    return play_batches(raw, mode, level, deadline, progress,
                        lambda rows: range(1, len(rows) + 1), _head, Graph)
