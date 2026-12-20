"""R4F upper layers. Only a committed child can become a parent source."""
from itertools import groupby
from operator import itemgetter

from . import v71
from .evidence import Graph, L0ThirdBspContext, base, geometry


def project(rows, units, level):
    by_idx = {row["idx"]: row for row in rows}
    result = []
    for ix, unit in enumerate(units, 1):
        lo, hi = unit["lo"], unit["hi"]
        chunk = [by_idx[k] for k in range(lo + 1, hi + 1)]
        if not lo < hi <= unit["event"] <= unit["at"] or not all(row["is_sure"] for row in chunk):
            raise ValueError("Unconfirmed or noncausal projection")
        if unit["x"] != chunk[0]["p1"] or unit["y"] != chunk[-1]["p2"]:
            raise ValueError("Projected endpoint differs from its physical source")
        roots = [k for row in chunk for k in row["source_root_l0_segment_indices"]]
        if not roots or roots != list(range(roots[0], roots[-1] + 1)):
            raise ValueError("Gap or duplicate in physical L0 sources")
        clock = by_idx[unit["at"]]
        seen = clock.get("seen_root", clock["source_root_l0_segment_indices"][-1])
        if roots[-1] > seen:
            raise ValueError("Projected endpoint is beyond the visible L0 batch")
        if result:
            prev = result[-1]
            if (prev["p2"] != unit["x"] or prev["t2"] != chunk[0]["t1"]
                    or prev["direction"] == unit["direction"] or prev["seen_root"] > seen
                    or prev["source_root_l0_segment_indices"][-1] + 1 != roots[0]):
                raise ValueError("Discontinuous projection or reversed confirmation clock")
        result.append(dict(
            idx=ix, name=f"L{level + 1}.{ix - 1}", p1=unit["x"], p2=unit["y"],
            t1=chunk[0]["t1"], t2=chunk[-1]["t2"],
            low=min(s["low"] for s in chunk), high=max(s["high"] for s in chunk),
            dir=unit["direction"].upper(), direction=unit["direction"], is_sure=True,
            source_level=f"L{level}", source_level_local_indices=[s["idx"] for s in chunk],
            source_root_l0_segment_indices=roots, seen_root=seen,
        ))
    return result


def _batch_ends(rows):
    # All child confirmations made on one physical L0 tick arrive together.
    end = 0
    last = None
    for clock, group in groupby(rows, key=itemgetter("seen_root")):
        if type(clock) is not int or (last is not None and clock <= last):
            raise ValueError("Invalid parent confirmation clock")
        last = clock
        end += sum(1 for _ in group)
        yield end


def _head(rows):
    ctx = L0ThirdBspContext(rows, protect_origin_prefix=True)
    # Keep the original order of the raw and qualified candidate passes.
    base.build_candidates(rows, third_bsp_context=ctx, _apply_reverse_origin_gate=False)
    eligible, diagnostics = base.build_candidates(rows, third_bsp_context=ctx)
    off, _, _, facts = base._resolve_dynamic_head_anchor(
        rows, eligible, diagnostics, endpoint_policy="legacy_compatible",
        third_bsp_context=ctx, unconfirmed_physical_tail=False,
    )
    return None if facts["status"].startswith("no_") else off


def _graph(rows, pred):
    graph = Graph(rows, pred)
    # Rank same-level vertices only. The graph and DD/GG keep the full envelope.
    graph.facts = geometry([
        dict(row, low=min(row["p1"], row["p2"]), high=max(row["p1"], row["p2"]))
        for row in rows
    ])
    return graph


def play(raw, mode="guarded", level=1, deadline=0, progress=None):
    if level not in (1, 2, 3) or any(
        row["source_level"] != f"L{level - 1}" or row["is_sure"] is not True for row in raw
    ):
        raise ValueError("Expected confirmed rows from the immediately lower layer")
    return v71.play_batches(raw, mode, level, deadline, progress, _batch_ends, _head, _graph)
