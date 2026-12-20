from pathlib import Path


# MQL indicators live under delivery/mql in ver8
DELIVERY = Path(__file__).resolve().parents[1] / "delivery" / "mql"


def _source(name: str) -> str:
    return (DELIVERY / name).read_text(encoding="utf-8")


def _function_body(source: str, signature: str) -> str:
    start = source.index(signature)
    brace = source.index("{", start)
    depth = 0
    for index in range(brace, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[brace + 1 : index]
    raise AssertionError(f"unterminated function: {signature}")


def test_heavy_drawing_is_not_run_synchronously_in_on_init() -> None:
    for name in ("DrawChanLinesv1_v2.mq5", "DrawChanSegments.mq5"):
        source = _source(name)
        on_init = _function_body(source, "int OnInit()")
        assert "DrawAllSegments();" not in on_init
        assert "EventSetMillisecondTimer" in on_init


def test_segment_indicator_has_revision_probe_fast_path() -> None:
    source = _source("DrawChanSegments.mq5")
    assert "TrustCachedObjectsOnSwitch" in source
    assert "RevisionProbeBytes" in source
    assert "ChanReadFilePrefix" in source


def test_shared_json_reader_prefers_binary_fast_path() -> None:
    source = _source("ChanMt5Common.mqh")
    body = _function_body(source, "bool ChanReadFileText")
    assert body.index("FILE_BIN") < body.index("FILE_TXT")


def test_centers_only_indicator_is_async_and_does_not_draw_segments() -> None:
    source = _source("DrawChanCentersOnly_v1.mq5")
    on_init = _function_body(source, "int OnInit()")
    assert "DrawAllCenters();" not in on_init
    assert "EventSetMillisecondTimer" in on_init
    assert "OBJ_RECTANGLE" in source
    assert "DrawSegmentsFromJsonSlot" not in source
    assert "OBJ_TREND" not in source


def test_lines_v2_reconciles_changed_revisions_and_aborts_failed_staging() -> None:
    source = _source("DrawChanLinesv1_v2.mq5")
    assert "input int    RefreshSeconds = 30;" in source
    assert "MathMin(RefreshSeconds, 30)" in source
    # Keep obsolete inputs for saved-chart compatibility, but never use them to
    # skip historical rows when a new revision is rendered.
    assert "QuickTailSegmentCount" in source
    assert "QuickTailReadBytes" in source
    assert "DRAW_UPDATED" in source
    assert "FullReconcileSeconds" in source
    segment_body = _function_body(source, "ENUM_DRAW_RESULT DrawSegmentsFromJsonSlot")
    assert "json = StringSubstr(json, StringLen(json) - tailChars);" not in segment_body
    assert "useTailRead" not in segment_body
    assert "quickStartIndex" not in segment_body
    assert "int created = 0;" in segment_body
    assert "bool reconcileDue" in segment_body
    assert segment_body.index("bool reconcileDue") < segment_body.index("return DRAW_UNCHANGED;")
    reuse = "if(!reconcileDue && TryReadRenderCache(cachePrefix, renderFingerprint, probeRevision"
    assert segment_body.index(reuse) < segment_body.index("FindSegmentArrayPosition")
    assert "SlotObjectsExist(actualPrefix, cachedObjectCount)" in segment_body
    assert segment_body.index("InvalidateRenderCache(cachePrefix)") < segment_body.index("int created = 0;")
    assert segment_body.index("created != expectedCount") < segment_body.index("WriteRenderCache(cachePrefix")
    cache_tag = _function_body(source, "string RenderCacheName")
    assert "CRYPT_HASH_SHA256" in cache_tag and "CRYPT_BASE64" in cache_tag
    assert "StringLen(base64) != 44" in cache_tag
    cache_read = _function_body(source, "bool TryReadRenderCache")
    assert "GlobalVariableGet(name, storedCount)" in cache_read
    cache_write = _function_body(source, "void WriteRenderCache")
    assert cache_write.index("GlobalVariableTemp(name)") < cache_write.index("GlobalVariableSet(name")
    assert "if(created != expectedCount)" in segment_body
    assert "FindMatchingJsonChar(json, bpos, 91, 93)" in segment_body
    assert "FindMatchingJsonChar(inner, ostart, 123, 125)" in segment_body
    assert segment_body.index("if(created != expectedCount)") < segment_body.index("// 删除多余对象")
    mismatch_block = segment_body[segment_body.index("if(created != expectedCount)") :]
    mismatch_block = mismatch_block[: mismatch_block.index("// 删除多余对象")]
    assert "AbortStagingChanges" in mismatch_block
    assert "return DRAW_FAILED;" in mismatch_block
    assert "lastFullReconcile = now;" in segment_body
    create_failure = segment_body[segment_body.index("if(!ObjectCreate") :]
    create_failure = create_failure[: create_failure.index("ObjectSetInteger")]
    assert "return DRAW_FAILED;" in create_failure
    assert "return false;" not in create_failure
    assert "continue;" not in create_failure


def test_lines_v2_auto_source_contract() -> None:
    source = _source("DrawChanLinesv1_v2.mq5")
    assert "VER7_CANONICAL" in source
    assert "VER6_SIDEPATH" in source
    assert "VER6_LEGACY" in source
    assert "FILE_MODIFY_DATE" in source
    assert "sidepath_generation.json" in source
    assert "L4_sidepath_mt5.json" in source
    assert "g_activeProfile" in source
    assert "g_drawStage >= 6" in source
    assert "GenerationMarkerUnchanged" in source
    assert "ClearAllLineObjects" in source
    assert "legacy" in source.lower()
    assert "SOURCE_PROBE_PENDING" in source
    assert "pendingFreshness" in source
    assert "active-invalid" not in source
    assert "CaptureCycleSnapshot" in source
    assert "SnapshotRevisionForStage" in source
    assert "CommitDataSource" in source
    assert "BeginDataSourceCycle" in source
    prepare_body = _function_body(source, "bool PrepareActiveCycle()")
    assert prepare_body.index("SelectDataSource") < prepare_body.index("SaveCommittedCycle")
    assert prepare_body.index("CaptureCycleSnapshot") < prepare_body.index("BeginDataSourceCycle")
    assert "CancelUnstartedCycle" in prepare_body
    assert "AbortCycleTransaction" not in prepare_body
    assert "ClearAllLineObjects" not in prepare_body
    assert "ChartRedraw" not in prepare_body
    assert "segment_level_revisions" in source
    assert "ActualRevisionForStage" in source
    assert "DRAW_FAILED" in source
    assert "STAGING_ABORT" in source
    assert "AbortCycleTransaction" in source
    assert "RestoreCommittedCycle" in source
    assert "g_cycleSnapshotActive = false" in source
    assert "g_cycleBackupActive" in source
    assert "g_cycleTransactionStarted" in source
    assert "if(!g_cycleTransactionStarted)" in source
    assert "ClearCycleBackupState" in source
    assert "g_selectedRevisionSignature" in source
    assert "markerAfterJson" in source
    assert "stagingCapacity" in source
    assert "g_drawStage++" in source
    stage_body = _function_body(source, "void DrawNextStage()")
    assert "DRAW_FAILED" in stage_body
    assert "return;" in stage_body[stage_body.index("DRAW_FAILED") :]
    assert "AbortCycleTransaction();" in stage_body
    end_gate = stage_body[stage_body.index("if(g_drawStage >= 6)") :]
    assert end_gate.index("GenerationMarkerUnchanged") < end_gate.index("CommitDataSource")
