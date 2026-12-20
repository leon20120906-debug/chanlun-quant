"""Keep each published line on the chart under its original name."""
import re
from pathlib import Path


def test_full_history_uses_existing_names_and_list_only_compaction():
    p = Path(__file__).resolve().parents[2] / "delivery/mql/DrawChanLinesv1_v2.mq5"
    src = p.read_text(encoding="utf-8-sig")
    assert 'return prefix + slotName + "_";' in src
    assert "created != expectedCount" in src
    assert "CHART_FIRST_VISIBLE_BAR" not in src
    assert "OBJPROP_TIMEFRAMES" not in src
    batch = src.split("bool UpdateGeneratedLineList()", 1)[1].split("int EffectiveRefreshSeconds()", 1)[0]
    assert "OBJPROP_HIDDEN,true" in batch
    assert "ObjectDelete" not in batch and "ObjectMove" not in batch
    assert not re.search(r"\b(?:ObjectName|ObjectsTotal)\s*\(", src)
    assert 'ObjectSetInteger(0, objName, OBJPROP_HIDDEN, true);' in src
    assert 'g_backupProfile==g_activeProfile' in src
    assert 'StringSubstr(inner,p,width)==StringSubstr(previous,p,width)' in src
    assert 'if(samePrefix && ObjectFind(0,actualPrefix+IntegerToString(created))>=0)' in src
    assert 'if(reason == REASON_CHARTCHANGE || reason == REASON_RECOMPILE)' in src
    assert "const bool   ShowBspSignals        = false;" in src
    assert "ObjectsDeleteAll(0, BspPrefix)" not in src
