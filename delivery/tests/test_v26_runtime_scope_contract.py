"""Publish only resolved V26 results; use the saved real regression cases."""
import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    ValidatedSidepathContractProof,
    validate_l0_to_l4_sidepath_bundle,
)

EVIDENCE = Path(__file__).resolve().parents[2] / "release/v26_tail_structure/results/evidence"


def saved_bundle(stub):
    return json.loads((EVIDENCE / stub / "bundle.json").read_text(encoding="utf-8"))


def test_usdjpy_unresolved_scope_cannot_obtain_publication_proof():
    bundle = saved_bundle("USDJPY_KL_TYPE_K_1M")
    previous = json.loads((EVIDENCE / "USDJPY_KL_TYPE_K_1M/contract.json").read_text(encoding="utf-8"))
    assert previous["passed"] is True  # The original publication gap.
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    assert validation["passed"] is False
    assert any("L3: V26" in error and "unresolved" in error for error in validation["errors"])
    with pytest.raises(ValueError):
        ValidatedSidepathContractProof.from_validation(bundle, validation)


def test_resolved_heng_seng_still_obtains_publication_proof():
    bundle = saved_bundle("恒生指数_KL_TYPE_K_1M")
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    assert validation["passed"], validation["errors"]
    ValidatedSidepathContractProof.from_validation(bundle, validation)


def test_newer_rule_name_keeps_source_closure_audit_identity():
    from chan_recursive_engine.pipeline.same_level_recursive import _strip_internal_state_provenance

    # Use the actual classifier payload layout instead of recreating its schema.
    report = json.loads((EVIDENCE / "恒生指数_KL_TYPE_K_1M/analysis_report.json").read_text(encoding="utf-8"))
    entry = next(item for item in report["levels"] if item["level"] == "L1")
    payload = entry["payload"]
    original_roots = [row["source_root_l0_segment_indices"] for row in payload["segments"]]
    assert original_roots and all(original_roots)
    payload["rule_version"] = "ver9_legal_whole_priority_v27_future_rule"
    scoped_report = {"levels": [entry]}
    result = _strip_internal_state_provenance(scoped_report)
    assert [row["source_root_l0_segment_indices"] for row in result["levels"][0]["payload"]["segments"]] == original_roots
    payload.setdefault("rules", {})["endpoint_policy"] = "strict"
    strict = _strip_internal_state_provenance(scoped_report)
    assert all("source_root_l0_segment_indices" not in row for row in strict["levels"][0]["payload"]["segments"])
