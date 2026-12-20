from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from chan_recursive_engine.production_api import expected_mt5_output_files


ROOT = Path(__file__).resolve().parents[1] / "mql"
INDICATOR = ROOT / "DrawChanSidepathL0L4.mq5"
CENTER_INDICATOR = ROOT / "DrawChanSidepathCentersL0L4.mq5"
FORMAL_INDICATOR = ROOT / "DrawChanLinesv1_v2.mq5"
COMBINED_INDICATOR = ROOT / "DrawChanLinesv1_v3.mq5"


def test_sidepath_indicator_is_independent_and_reads_all_five_levels() -> None:
    source = INDICATOR.read_text(encoding="utf-8-sig")

    assert FORMAL_INDICATOR.is_file()
    canonical_files = expected_mt5_output_files("sidepath", stub="{SYMBOL}_KL_TYPE_K_1M")
    for level in range(5):
        assert f"ShowL{level}" in source
        assert f'"{canonical_files[level * 2]}"' in source
        assert f'"sidepath_l{level}_"' in source
    assert "g_drawStage >= 5" in source
    assert "DrawSidepathSlot" in source
    assert "Chan Sidepath L0-L4" in source
    assert "RequireGenerationConsistency = true" in source
    assert '"{SYMBOL}_KL_TYPE_K_1M_generation.json"' in source
    assert "PrepareGenerationCycle" in source
    assert "GenerationSlotReady" in source
    assert "GenerationMarkerUnchanged" in source


def test_ea_smoke_writer_imports_formal_boundary_and_exposes_help() -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "write_ea_smoke_signal.py"
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [sys.executable, str(script), "--help"],
        cwd=str(script.parents[1]),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Write a manual mt5_ea_signal_v1" in result.stdout


def test_sidepath_indicator_has_no_old_bsp_reader() -> None:
    source = INDICATOR.read_text(encoding="utf-8-sig")
    assert "ShowBspSignals" not in source
    assert "_bsp_flow.json" not in source
    assert "DrawBspEventObjectsFromArray" not in source


def test_sidepath_center_indicator_supports_all_levels_and_generation_gate() -> None:
    source = CENTER_INDICATOR.read_text(encoding="utf-8-sig")
    for level in range(5):
        assert f"ShowL{level}Centers" in source
        assert f"_KL_TYPE_K_1M_L{level}_centers.json" in source
    assert 'GenerationFile = "{SYMBOL}_KL_TYPE_K_1M_generation.json"' in source
    assert "center_level_revisions" in source
    assert "RequireGenerationConsistency = true" in source
    assert "CenterReadFilePrefix(fileName, 512, json)" in source
    assert "FileReadArray(handle, bytes, 0, requested)" in source
    probe_start = source.index("string ProbeCenterRevision")
    assert source.index('if(revision != "")', probe_start) < source.index(
        'if(!CenterReadFileText(fileName, json))', probe_start
    )
    assert source.index('return ChanGetJsonValue(json, "revision");', probe_start) > source.index(
        'if(!CenterReadFileText(fileName, json))', probe_start
    )
    cycle = source.split("bool CenterWorkUnit()", 1)[1].split("int OnInit()", 1)[0]
    assert cycle.index("CenterReadGenerationMarker()") < cycle.index("CenterManifestMatchesCandidate()")
    assert cycle.index("CenterStartReadLevel(level)") < cycle.index("CenterGenerationStillMatches()")
    assert cycle.index("CenterGenerationStillMatches()") < cycle.index("g_centerState = CENTER_STATE_COMMIT;")
    data = source.split("void CenterStartReadLevel(", 1)[1].split("bool CenterWriteSlotMeta(", 1)[0]
    assert data.index("revision != expectedRevision") < data.index('ChanExtractJsonArrayByKey(g_centerParseJson, "centers")')
    assert 'ChanExtractJsonArrayByKey(g_centerParseJson, "preview_centers")' in data
    assert "DeleteCenterLevelObjects" in source
    assert "[SIDE_PATH_CENTER_RUNTIME] INIT" in source
    assert "if(DeleteObjectsOnRemove)" in source
    assert "reason == REASON_CHARTCHANGE" in source


def test_sidepath_center_indicator_reconciles_sparse_stale_objects_and_labels() -> None:
    source = CENTER_INDICATOR.read_text(encoding="utf-8-sig")
    assert "ObjectsTotal(0, 0, -1)" not in source
    assert "CenterCleanupExactBatch()" in source
    assert "CenterCleanupFilteredBatch()" in source
    for object_type in ("OBJ_RECTANGLE", "OBJ_TEXT", "OBJ_LABEL"):
        assert f"return {object_type};" in source
    assert "IsOwnedCenterBankObject(name," in source
    assert "IsOwnedCenterLegacyObject(name)" in source
    assert 'ChanGetJsonValue(obj, "lifecycle_state")' in source
    assert "LIVE_TAIL_OPEN" in source


def test_combined_indicator_clears_centers_when_snapshot_level_becomes_empty() -> None:
    source = COMBINED_INDICATOR.read_text(encoding="utf-8-sig")
    assert source.count("return DeleteStalePairObjects(actualPrefix, 0) > 0;") >= 2
    assert "ObjectsTotal(0, 0, -1)" in source
    assert 'ObjectDelete(0, actualPrefix + "label_" + IntegerToString(rendered));' in source


def test_sidepath_indicator_cleans_owned_objects_without_hurting_period_switch_cache() -> None:
    source = INDICATOR.read_text(encoding="utf-8-sig")
    assert "input bool   DeleteObjectsOnRemove = true;" in source
    assert "reason != REASON_CHARTCHANGE" in source
    for level in range(1, 6):
        assert f'DeleteOldPrefixedObjects(BuildSlotPrefix(Prefix{level}, "L{level - 1}"));' in source
    assert "[SIDE_PATH_RUNTIME] INIT" in source
    assert "[SIDE_PATH_RUNTIME] DRAW_COMPLETE" in source
    assert "[SIDE_PATH_RUNTIME] DEINIT" in source
