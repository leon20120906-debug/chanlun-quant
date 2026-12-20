import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from _paths import add_project_paths

add_project_paths()

from a_share_scanner.scanner import build_official_failure_diagnostics
from chan_recursive_engine.pipeline.staged_dependencies import DependencyClosureRequired


def test_dependency_failure_keeps_repair_evidence_without_granting_success():
    evidence = {
        "status": "failed", "level": "L1",
        "repair": {"rejection_reasons": ["source_scope_not_closed"]},
    }
    error = DependencyClosureRequired("V51_parent_not_repaired", evidence)
    expected = deepcopy(evidence)
    diagnostics = build_official_failure_diagnostics("sh.600059", error)
    assert diagnostics["failure_context"]["dependency_closure_reason"] == "V51_parent_not_repaired"
    assert diagnostics["failure_context"]["dependency_evidence"] == expected
    assert diagnostics["fail_closed"] is True and diagnostics["candidate_count"] == 0
    assert diagnostics["same_level_rules"] == "unchanged"
    assert diagnostics["final_walk_rules"] == "unchanged"
    assert diagnostics["quality_gate"] == "unchanged"
    error.evidence["repair"]["rejection_reasons"].append("later_mutation")
    assert diagnostics["failure_context"]["dependency_evidence"] == expected
