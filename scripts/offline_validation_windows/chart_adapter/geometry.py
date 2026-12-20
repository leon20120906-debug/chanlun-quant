"""Read-only endpoint and provenance geometry from the frozen PERF9 viewer.

The geometry checks and transforms below retain the original GC7000 viewer
semantics. Windows run identity and receipt handling live in build_charts.py.
"""

import math

LEVELS = ("L0", "L1", "L2", "L3", "L4")
UNIT_FIELDS = (
    "final_unit_id", "label", "unit_type", "start_seg_idx", "end_seg_idx",
    "segment_indices", "segment_count", "direction", "start_price", "end_price",
    "is_sure", "completion_state", "completion_confirming_seg_idx",
    "decision_asof_seg_idx", "completion_evidence", "recursive_projection_blocked",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def encode_runs(values):
    encoded = []
    for value in values:
        require(type(value) is int, "Source index is not an integer")
        if encoded and value == encoded[-1][1] + 1:
            encoded[-1][1] = value
        else:
            encoded.append([value, value])
    require([i for start, end in encoded for i in range(start, end + 1)] == values, "Run encoding changed source order")
    return encoded


def verified_geometry(raw_levels, market, verifier):
    by_root = {row["idx"]: row for row in market}
    endpoint_comparisons = 0
    columns = list(market[0])
    require(all(set(row) == set(columns) for row in market), "Source columns are not uniform")
    packed_market = [[row[key] for key in columns] for row in market]
    require([dict(zip(columns, row)) for row in packed_market] == market, "Source packing changed fields")

    def check_endpoints(roots, p0, p1, t0, t1):
        nonlocal endpoint_comparisons
        require(bool(roots) and all(type(root) is int and root in by_root for root in roots), "Unknown root source")
        require(roots == list(range(roots[0], roots[-1] + 1)), "Noncontiguous root mapping cannot use this boundary coordinate adapter")
        require(all(type(price) in (int, float) and math.isfinite(price) for price in (p0, p1)), "Invalid endpoint price")
        require((p0, t0) == (by_root[roots[0]]["p1"], by_root[roots[0]]["t1"])
                and (p1, t1) == (by_root[roots[-1]]["p2"], by_root[roots[-1]]["t2"]), "Geometry endpoint does not match actual root price/time")
        endpoint_comparisons += 2

    def segment(row):
        roots = row["source_root_l0_segment_indices"]
        require(type(row["idx"]) is int and type(row["is_sure"]) is bool, "Published source identity/confirmation has wrong type")
        check_endpoints(roots, row["p1"], row["p2"], row["t1"], row["t2"])
        return {"id": row["idx"], "name": row.get("name"), "sourceLevel": row["source_level"],
                "sourceUnitId": row.get("source_final_unit_id"), "sourceUnitLabel": row.get("source_final_unit_label"),
                "localRuns": encode_runs(row["source_level_local_indices"]), "rootRuns": encode_runs(roots),
                "rootCount": len(roots), "x0": roots[0] - 1, "x1": roots[-1], "p0": row["p1"], "p1": row["p2"],
                "t0": row["t1"], "t1": row["t2"], "high": row["high"], "low": row["low"],
                "direction": row.get("direction", str(row["dir"]).lower()), "confirmed": row["is_sure"],
                "singleTurn": row.get("single_segment_turn", False)}

    levels = []
    expected_counts = verifier["formal_level_counts"]
    verified_levels = {level["level"]: level for level in verifier["levels"]}
    for level in LEVELS:
        raw = raw_levels.get(level)
        if raw is None:
            levels.append({"level": level, "availability": "not_extracted", "expectedFormalCount": expected_counts.get(level),
                           "classified": None, "formal": [], "watch": [], "publishedWatch": [], "units": []})
            continue
        formal = [segment(row) for row in raw["formal_segments"]]
        watch = [segment(row) for row in raw["watch_segments"]]
        published_watch = [segment(row) for row in raw.get("published_watch_segments") or []]
        require(len(formal) == expected_counts[level] and all(row["confirmed"] is True for row in formal), "Formal count/confirmation mismatch")
        native = {row["idx"]: row for row in raw["native_input_segments"]}
        units = []
        for unit in raw["native_final_units"]:
            indices = unit["segment_indices"]
            require(type(unit["final_unit_id"]) is int and type(unit["is_sure"]) is bool, "Native identity/confirmation type mismatch")
            require(indices == list(range(unit["start_seg_idx"], unit["end_seg_idx"] + 1))
                    and len(indices) == unit["segment_count"], "Native source interval mismatch")
            roots = [root for index in indices for root in native[index]["source_root_l0_segment_indices"]]
            left, right = native[indices[0]], native[indices[-1]]
            check_endpoints(roots, unit["start_price"], unit["end_price"], left["t1"], right["t2"])
            if unit["unit_type"] == "walk":
                require(unit["is_sure"] is True and unit["completion_state"] == "complete", "Noncomplete native walk")
            elif unit["unit_type"] == "boundary_pending":
                require(unit["is_sure"] is False and unit["completion_state"] == "forming", "False native pending status")
            units.append({"id": unit["final_unit_id"], "label": unit["label"], "type": unit["unit_type"],
                          "localStart": indices[0], "localEnd": indices[-1], "localRuns": encode_runs(indices),
                          "rootRuns": encode_runs(roots), "rootCount": len(roots), "segmentCount": len(indices),
                          "x0": roots[0] - 1, "x1": roots[-1], "p0": unit["start_price"], "p1": unit["end_price"],
                          "t0": left["t1"], "t1": right["t2"], "confirmed": unit["is_sure"],
                          "completion": unit.get("completion_state"), "confirmingLocalIdx": unit.get("completion_confirming_seg_idx"),
                          "completionEvidence": unit.get("completion_evidence"), "decisionAsOfLocalIdx": unit.get("decision_asof_seg_idx")})
        classified = raw["classified_at_this_level"]
        require(type(classified) is bool, "Classification availability is not explicit")
        if classified:
            check = verified_levels[level]
            require(len(native) == check["input_count"] and len(units) == check["final_unit_count"], "Native counts differ from verifier")
            require(sum(unit["type"] == "walk" for unit in units) == check["completed_confirmed_walk_count"]
                    and sum(unit["type"] == "boundary_pending" for unit in units) == check["forming_pending_count"], "Native completion/pending counts differ from verifier")
        else:
            require(not native and not units, "Unexecuted level contains native classification")
        levels.append({"level": level, "availability": "extracted", "classified": classified,
                       "formal": formal, "watch": watch, "publishedWatch": published_watch, "units": units})
    for lower, upper in zip(levels, levels[1:]):
        if lower["availability"] != "extracted" or upper["availability"] != "extracted":
            continue
        completed = [unit for unit in lower["units"] if unit["type"] == "walk"]
        if lower["classified"]:
            require(len(completed) == len(upper["formal"]), "Native-to-formal count mismatch")
            for unit, row in zip(completed, upper["formal"]):
                require(all(unit[key] == row[key] for key in ("p0", "p1", "t0", "t1", "rootRuns"))
                        and unit["id"] == row["sourceUnitId"], "Native-to-formal geometry or identity mismatch")
    require(not levels[-1]["classified"] and not levels[-1]["units"], "L4 must be terminal output, never a copied native level")
    complete = all(level["availability"] == "extracted" for level in levels)
    require(complete, "Every requested level needs its saved geometry")
    return {
        "completeFiveLevels": complete,
        "sourceCount": len(market),
        "sourceColumns": columns,
        "sourceRows": packed_market,
        "levels": levels,
        "coordinateRule": (
            "Actual one-based L0 source boundaries: first root minus one "
            "to last root; not elapsed time."
        ),
        "pendingRule": (
            "Dashed native lines only from actual boundary_pending units; "
            "published watch remains separately recorded."
        ),
        "geometryQA": {
            "passed": True,
            "endpointComparisonsIncludingWatchCopies": endpoint_comparisons,
            "allInputFieldsPreserved": True,
            "allRootOrdersPreserved": True,
            "nativeToNextFormalComparedWhereAvailable": True,
            "missingLevels": [],
        },
    }
