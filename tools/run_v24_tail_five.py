"""Recompute and render the right-edge complete-walk/forming-tail view.

The default universe is deliberately limited to five saved V22 full-history
L0 inputs.  Production results are written below ``var/v24_tail_five``; the
frozen V22 tree is read only for a separately numbered before/after table.

Examples::

    python tools/run_v24_tail_five.py
    python tools/run_v24_tail_five.py --symbol XAUUSD --skip-index
    python tools/run_v24_tail_five.py --render-only

The second form is suitable for disjoint worker processes.  Run the third
form once after all workers finish to rebuild the aggregate report.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import html
import json
import os
import shutil
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT_ROOT = ROOT / "data" / "v22" / "inputs"
DEFAULT_OUTPUT_ROOT = ROOT / "var" / "v24_tail_200_five"
LEVELS = ("L0", "L1", "L2", "L3", "L4")
EXECUTION_LEVELS = LEVELS[:-1]
DEFAULT_STUBS = (
    "XAUUSD_KL_TYPE_K_1M",
    "比特币_KL_TYPE_K_1M",
    "以太坊_KL_TYPE_K_1M",
    "纳斯达克100_KL_TYPE_K_1M",
    "德国40指数_KL_TYPE_K_1M",
)
ALIASES = {
    "xauusd": DEFAULT_STUBS[0],
    "黄金": DEFAULT_STUBS[0],
    "比特币": DEFAULT_STUBS[1],
    "btc": DEFAULT_STUBS[1],
    "btcusdt": DEFAULT_STUBS[1],
    "以太坊": DEFAULT_STUBS[2],
    "eth": DEFAULT_STUBS[2],
    "ethusdt": DEFAULT_STUBS[2],
    "纳斯达克100": DEFAULT_STUBS[3],
    "nasdaq100": DEFAULT_STUBS[3],
    "nas100": DEFAULT_STUBS[3],
    "德国40": DEFAULT_STUBS[4],
    "德国40指数": DEFAULT_STUBS[4],
    "ger40": DEFAULT_STUBS[4],
}

sys.path[:0] = [
    str(ROOT),
    str(ROOT / "delivery" / "src"),
    str(ROOT / "rust_core" / "src"),
    str(ROOT / "scripts"),
]
os.environ["CHAN_L0_RULESET"] = "ver9"
os.environ["CHAN_L0_ENDPOINT_POLICY"] = "legacy_compatible"

from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION  # noqa: E402
from chan_recursive_engine.pipeline.same_level_delivery import (  # noqa: E402
    sidepath_algorithm_revision,
    write_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (  # noqa: E402
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.production_api import (  # noqa: E402
    build_authoritative_sidepath_outcome,
    expected_mt5_output_files,
    validate_mt5_output_contract,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write_json(path: Path, value: Any) -> None:
    """Stream JSON to an atomic sibling file to avoid a second huge string."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")
    os.replace(temporary, path)


def _write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(value, encoding="utf-8")
    os.replace(temporary, path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _integer(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _direction(row: Mapping[str, Any]) -> str:
    token = str(row.get("direction") or row.get("dir") or "").lower()
    if token in {"up", "down"}:
        return token
    return "up" if _number(row.get("p2")) >= _number(row.get("p1")) else "down"


def _compact_segment(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "idx": _integer(row.get("idx")),
        "name": str(row.get("name") or ""),
        "p1": _number(row.get("p1")),
        "p2": _number(row.get("p2")),
        "high": _number(row.get("high"), max(_number(row.get("p1")), _number(row.get("p2")))),
        "low": _number(row.get("low"), min(_number(row.get("p1")), _number(row.get("p2")))),
        "direction": _direction(row),
        "is_sure": row.get("is_sure"),
        "t1": str(row.get("t1") or ""),
        "t2": str(row.get("t2") or ""),
    }


def _algorithm_rule_version(bundle: Mapping[str, Any]) -> str:
    report = bundle.get("analysis_report") or {}
    for entry in report.get("levels") or []:
        version = (entry.get("payload") or {}).get("rule_version")
        if version:
            return str(version)
    return str(RULE_VERSION)


def _level_run_map(bundle: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for run in (bundle.get("manifest") or {}).get("level_runs") or []:
        level = str(run.get("level") or "")
        if level in result:
            raise ValueError(f"duplicate formal level run: {level}")
        result[level] = run
    return result


def _formal_context(bundle: Mapping[str, Any]) -> Mapping[str, Any]:
    context = (((bundle.get("manifest") or {}).get("coordinate_context") or {}).get("formal") or {}).get("levels")
    if not isinstance(context, Mapping):
        raise ValueError("bundle is missing formal coordinate_context levels")
    return context


def _unit_indices(unit: Mapping[str, Any]) -> list[int]:
    values = [_integer(value) for value in unit.get("segment_indices") or []]
    result = [value for value in values if value is not None]
    if not result:
        raise ValueError(f"formal unit has no segment_indices: {unit.get('final_unit_id')}")
    return result


def _audit_by_unit(run: Mapping[str, Any]) -> dict[int, Mapping[str, Any]]:
    audit = run.get("fallback_after") or {}
    result: dict[int, Mapping[str, Any]] = {}
    for row in audit.get("unit_audits") or []:
        unit_id = _integer(row.get("final_unit_id"))
        if unit_id is None:
            continue
        if unit_id in result:
            raise ValueError(f"duplicate audit final_unit_id: {unit_id}")
        result[unit_id] = row
    return result


def _compact_unit(
    unit: Mapping[str, Any],
    row_by_idx: Mapping[int, Mapping[str, Any]],
    audit: Mapping[str, Any] | None,
) -> dict[str, Any]:
    indices = _unit_indices(unit)
    if any(index not in row_by_idx for index in indices):
        raise ValueError(f"formal unit references missing geometry: {indices[0]}-{indices[-1]}")
    first, last = row_by_idx[indices[0]], row_by_idx[indices[-1]]
    audit = audit or {}
    audit_start = _integer(audit.get("start_seg_idx"))
    audit_end = _integer(audit.get("end_seg_idx"))
    if audit and (audit_start != indices[0] or audit_end != indices[-1]):
        raise ValueError(
            f"audit/formal range mismatch for unit {unit.get('final_unit_id')}: "
            f"{audit_start}-{audit_end} != {indices[0]}-{indices[-1]}"
        )
    endpoint_prices = [
        price
        for index in indices
        for price in (
            _number(row_by_idx[index].get("p1")),
            _number(row_by_idx[index].get("p2")),
        )
    ]
    kind = str(unit.get("unit_type") or "")
    default_status = "pending" if kind == "boundary_pending" else "unknown"
    return {
        "final_unit_id": _integer(unit.get("final_unit_id")),
        "unit_type": kind,
        "direction": str(unit.get("direction") or _direction(first)),
        "start_seg_idx": indices[0],
        "end_seg_idx": indices[-1],
        "segment_count": len(indices),
        "segment_indices": indices,
        "start_price": _number(first.get("p1")),
        "end_price": _number(last.get("p2")),
        "range_low": min(endpoint_prices),
        "range_high": max(endpoint_prices),
        "is_sure": unit.get("is_sure"),
        "confirmation_status": str(unit.get("confirmation_status") or ""),
        "audit_status": str(audit.get("status") or default_status),
        "audit_issues": list(audit.get("issue_types") or []),
        "endpoint": dict(audit.get("endpoint_audit") or {}),
    }


def _extract_level(
    bundle: Mapping[str, Any],
    level: str,
    window: int,
    formal: Mapping[str, Any],
    runs: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    level_payload = (bundle.get("levels") or {}).get(level) or {}
    rows = list(level_payload.get("segments") or [])
    row_by_idx: dict[int, Mapping[str, Any]] = {}
    for row in rows:
        index = _integer(row.get("idx"))
        if index is None or index in row_by_idx:
            raise ValueError(f"{level}: invalid or duplicate segment idx")
        row_by_idx[index] = row
    formal_level = formal.get(level) or {}
    declared_count = _integer(formal_level.get("segment_count"))
    if declared_count is not None and declared_count != len(rows):
        raise ValueError(f"{level}: formal coordinate segment count disagrees with geometry")
    view_rows = rows[-window:]
    view_indices = {_integer(row.get("idx")) for row in view_rows}
    if level == "L4":
        return {
            "mode": "output_only",
            "total_segment_count": len(rows),
            "window_count": len(view_rows),
            "window_start_idx": _integer(view_rows[0].get("idx")) if view_rows else None,
            "window_end_idx": _integer(view_rows[-1].get("idx")) if view_rows else None,
            "segments": [_compact_segment(row) for row in view_rows],
            "note": "L4 是正式输出终点，不执行 L4→L5 划分。",
        }

    run = runs.get(level)
    if not rows and run is None:
        units = list(formal_level.get("final_units") or [])
        if units:
            raise ValueError(f"{level}: empty formal geometry has classified units")
        return {
            "mode": "execution",
            "execution_status": "not_run",
            "total_segment_count": 0,
            "formal_unit_count": 0,
            "complete_walk_count": 0,
            "window_count": 0,
            "window_start_idx": None,
            "window_end_idx": None,
            "segments": [],
            "visible_units": [],
            "last_complete_walks": [],
            "trailing_units": [],
            "audit": {
                "status": "not_run",
                "audited_walk_count": None,
                "pass_count": None,
                "fail_count": None,
                "pending_count": None,
                "excluded_count": None,
            },
            "coverage": {
                "exact_once": True,
                "input_count": 0,
                "covered_count": 0,
                "first_idx": None,
                "last_idx": None,
            },
        }
    if run is None:
        raise ValueError(f"{level}: populated formal geometry is missing its level run")
    audit = run.get("fallback_after") or {}
    fail_count = _integer(audit.get("fail_count"))
    if fail_count is None or fail_count < 0:
        raise ValueError(f"{level}: missing formal audit fail_count")
    audits = _audit_by_unit(run)
    units = [
        _compact_unit(unit, row_by_idx, audits.get(_integer(unit.get("final_unit_id"))))
        for unit in formal_level.get("final_units") or []
    ]
    flattened = [index for unit in units for index in unit["segment_indices"]]
    expected = list(row_by_idx)
    exact_once = flattened == expected and len(flattened) == len(set(flattened))
    if not exact_once:
        raise ValueError(f"{level}: formal units do not cover formal geometry exactly once")
    visible_units = [
        {key: value for key, value in unit.items() if key != "segment_indices"}
        for unit in units
        if view_indices.intersection(unit["segment_indices"])
    ]
    complete = [unit for unit in units if unit["unit_type"] == "walk"]
    last_walk_position = max(
        (position for position, unit in enumerate(units) if unit["unit_type"] == "walk"),
        default=-1,
    )
    trailing = units[last_walk_position + 1 :]
    return {
        "mode": "execution",
        "execution_status": str(formal_level.get("execution_status") or "executed"),
        "total_segment_count": len(rows),
        "formal_unit_count": len(units),
        "complete_walk_count": len(complete),
        "window_count": len(view_rows),
        "window_start_idx": _integer(view_rows[0].get("idx")) if view_rows else None,
        "window_end_idx": _integer(view_rows[-1].get("idx")) if view_rows else None,
        "segments": [_compact_segment(row) for row in view_rows],
        "visible_units": visible_units,
        "last_complete_walks": complete[-3:],
        "trailing_units": trailing,
        "audit": {
            "status": "audited",
            "audited_walk_count": _integer(audit.get("audited_walk_count")),
            "pass_count": _integer(audit.get("pass_count")),
            "fail_count": fail_count,
            "pending_count": _integer(audit.get("pending_count")),
            "excluded_count": _integer(audit.get("excluded_count")),
        },
        "coverage": {
            "exact_once": exact_once,
            "input_count": len(expected),
            "covered_count": len(flattened),
            "first_idx": expected[0] if expected else None,
            "last_idx": expected[-1] if expected else None,
        },
    }


def extract_tail_data(
    bundle: Mapping[str, Any],
    *,
    input_count: int,
    input_sha256: str,
    window: int,
) -> dict[str, Any]:
    formal = _formal_context(bundle)
    runs = _level_run_map(bundle)
    levels = {
        level: _extract_level(bundle, level, window, formal, runs)
        for level in LEVELS
    }
    for position, level in enumerate(EXECUTION_LEVELS):
        pending_ids = {
            _integer(unit.get("final_unit_id"))
            for unit in (formal.get(level) or {}).get("final_units") or []
            if str(unit.get("unit_type") or "") == "boundary_pending"
        }
        pending_ids.discard(None)
        next_level = LEVELS[position + 1]
        projected_ids = {
            _integer(row.get("source_final_unit_id"))
            for row in ((bundle.get("levels") or {}).get(next_level) or {}).get("segments") or []
        }
        projected_ids.discard(None)
        leaked = sorted(pending_ids.intersection(projected_ids))
        if leaked:
            raise ValueError(f"{level}: boundary_pending units projected into {next_level}: {leaked}")
        levels[level]["pending_projection"] = {
            "next_level": next_level,
            "pending_final_unit_ids": sorted(pending_ids),
            "not_projected": True,
        }
    audit_failures = {
        level: levels[level]["audit"]["fail_count"] for level in EXECUTION_LEVELS
    }
    return {
        "schema_version": "v24_right_edge_tail_evidence_v1",
        "generated_at_utc": _utc_now(),
        "symbol": str(bundle.get("symbol") or ""),
        "base_level": str(bundle.get("base_level") or "1M"),
        "input": {
            "kind": "latest saved L0 segment sample, not OHLC",
            "count": input_count,
            "sha256": input_sha256,
        },
        "rule_version": _algorithm_rule_version(bundle),
        "algorithm_revision": str((bundle.get("manifest") or {}).get("algorithm_revision") or ""),
        "formal_coordinate_revision": str((((bundle.get("manifest") or {}).get("coordinate_context") or {}).get("formal") or {}).get("revision") or ""),
        "window_size": window,
        "audit_failures": audit_failures,
        "levels": levels,
        "coordinate_note": "每个版本分别使用自身 formal coordinate_context 编号；高层编号不能跨版本逐号对齐。",
    }


def _comparison_from_v22(
    stub: str,
    *,
    v22_root: Path,
    input_count: int,
    input_sha256: str,
    window: int,
) -> dict[str, Any]:
    folder = v22_root / stub
    bundle_path = folder / "bundle.json"
    if not bundle_path.is_file():
        return {"available": False, "reason": f"missing {bundle_path}"}
    baseline = _load_json(bundle_path)
    try:
        extracted = extract_tail_data(
            baseline,
            input_count=input_count,
            input_sha256=input_sha256,
            window=window,
        )
        return {
            "available": True,
            "source": str(bundle_path),
            "rule_version": extracted["rule_version"],
            "algorithm_revision": extracted["algorithm_revision"],
            "levels": {
                level: {
                    "total_segment_count": extracted["levels"][level]["total_segment_count"],
                    "last_complete_walks": extracted["levels"][level].get("last_complete_walks", []),
                    "trailing_units": extracted["levels"][level].get("trailing_units", []),
                }
                for level in LEVELS
            },
            "coordinate_note": extracted["coordinate_note"],
        }
    finally:
        del baseline
        gc.collect()


def _input_payload(path: Path) -> tuple[str, str, list[dict[str, Any]], dict[str, Any]]:
    payload = _load_json(path)
    rows = payload.get("segments")
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"missing saved L0 segments: {path}")
    symbol = str(payload.get("symbol") or path.parent.name.removesuffix("_KL_TYPE_K_1M"))
    base_level = str(payload.get("base_level") or "1M")
    return symbol, base_level, [dict(row) for row in rows], dict(payload)


def _prepare_sample(path: Path, *, limit: int) -> tuple[str, str, list[dict[str, Any]], dict[str, Any]]:
    symbol, base_level, available_rows, source_payload = _input_payload(path)
    selected = available_rows[-limit:]
    if not selected:
        raise ValueError(f"sample is empty: {path}")
    source_indices = [
        int(row.get("sample_source_idx", row.get("idx")))
        for row in selected
    ]
    local_rows: list[dict[str, Any]] = []
    for local_idx, (row, source_idx) in enumerate(zip(selected, source_indices), start=1):
        local = dict(row)
        local["sample_source_idx"] = source_idx
        local["idx"] = local_idx
        local["name"] = f"seg{local_idx}"
        local["source_root_l0_segment_indices"] = [local_idx]
        local["source_l0_segment_indices"] = [local_idx]
        local["source_level_local_indices"] = [local_idx]
        local_rows.append(local)
    inherited = dict(source_payload.get("sampling") or {})
    source_hash = str(inherited.get("source_sha256") or _sha256(path))
    original_count = int(inherited.get("original_segment_count") or len(available_rows))
    sampling = {
        **inherited,
        "kind": f"latest_{len(local_rows)}_saved_L0_segments_local_coordinates",
        "source_path": str(inherited.get("source_path") or path),
        "source_sha256": source_hash,
        "original_segment_count": original_count,
        "selected_segment_count": len(local_rows),
        "source_original_range": [source_indices[0], source_indices[-1]],
        "local_sample_range": [1, len(local_rows)],
        "local_to_saved_l0_idx": source_indices,
        "historical_context_truncated": original_count > len(local_rows),
        "identity_policy": "sample-local idx/root/local identities; sample_source_idx preserves saved L0 idx",
    }
    sample_payload = {
        "schema_version": "v24_tail_sample_input_v1",
        "symbol": symbol,
        "base_level": base_level,
        "segments": local_rows,
        "sampling": sampling,
    }
    return symbol, base_level, local_rows, sample_payload


def _js_payload(value: Mapping[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def render_symbol_html(data: Mapping[str, Any]) -> str:
    template = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>V24 尾部走势</title>
<style>body{margin:0;background:#f5f1e8;color:#24231f;font:17px/1.6 "Times New Roman","KaiTi","STKaiti","楷体",serif}main{max-width:1350px;margin:auto;padding:24px}.card{background:#fffdf8;border:1px solid #d9d1c2;border-radius:12px;padding:18px;margin:16px 0}.muted{color:#777268;font-size:14px}.ok{color:#28735a}.bad{color:#a63c35}button{font:inherit;padding:7px 20px;border:1px solid #bcb4a4;background:white;border-radius:6px;cursor:pointer;margin-right:8px}.active{background:#264b3e;color:white}canvas{width:100%;height:440px}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:9px;border-bottom:1px solid #ded8cd}a{color:#226a90}.columns{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:850px){.columns{grid-template-columns:1fr}}code{font:14px "Times New Roman",serif;overflow-wrap:anywhere}</style>
<main><a href="../../report.html">← 五品种总览</a><h1 id="title"></h1><div id="source" class="muted"></div><section class="card"><div id="tabs"></div><h2 id="levelTitle"></h2><div id="chartNote" class="muted"></div><canvas id="chart"></canvas><div class="muted">红／绿细线：当层 seg；绿色粗线：完整走势；橙色虚线：发展中。横轴为本层正式局部编号。</div></section><section id="validation" class="card"></section><div class="columns"><section class="card"><h2>最后三个完整走势</h2><div id="walks"></div></section><section class="card"><h2>最后完整走势之后</h2><div id="tail"></div></section></div><section class="card muted">数据：<a href="input.json">200根样本与原始来源</a> · <a href="bundle.json">正式结果</a> · <a href="contract.json">走势契约</a> · <a href="mt5_contract.json">MT5 JSON契约</a><div id="rule"></div></section></main>
<script id="data" type="application/json">__DATA__</script><script>
const D=JSON.parse(document.getElementById('data').textContent),$=id=>document.getElementById(id),esc=x=>String(x??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),fmt=x=>Number(x).toLocaleString('en-US',{maximumFractionDigits:5}),kind=u=>u.unit_type==='walk'?'完整走势':u.unit_type==='boundary_pending'?'发展中':u.unit_type==='historical_prefix_residual'?'历史前缀':'阻断';
let selected='L0';
$('title').textContent=D.symbol+' · V24 完整走势＋发展中';document.title=$('title').textContent;
const raw=D.input?.count??200,range=D.sampling?.source_original_range??[],formal=D.levels.L0.total_segment_count;
$('source').textContent=`最新 ${raw} 根保存 L0 seg；原保存编号 ${range.join('–')}。正式 L0 为 ${formal} 根；样本左端 ${raw-formal} 根历史前缀仍保存在输入与分析报告中。仅以截取样本重算，不代表全历史切口。`;
$('rule').textContent='规则：'+D.rule_version+'；算法指纹：'+D.algorithm_revision;
$('tabs').innerHTML=['L0','L1','L2','L3','L4'].map(l=>`<button data-level="${l}">${l}</button>`).join('');
function table(units){if(!units?.length)return '<p class="muted">无</p>';return '<table><tr><th>状态</th><th>编号／方向</th><th>起价 → 终价</th><th>审计</th></tr>'+units.map(u=>`<tr><td>${kind(u)}</td><td>${u.start_seg_idx}–${u.end_seg_idx}／${u.direction==='up'?'上涨':'下跌'}</td><td>${fmt(u.start_price)} → ${fmt(u.end_price)}</td><td>${u.audit_status==='pass'?'通过':u.audit_status==='pending'?'发展中':esc(u.audit_status)}</td></tr>`).join('')+'</table>'}
function draw(){const d=D.levels[selected],rows=d.segments??[],canvas=$('chart'),c=canvas.getContext('2d'),ratio=devicePixelRatio||1,w=canvas.clientWidth,h=440;canvas.width=w*ratio;canvas.height=h*ratio;c.scale(ratio,ratio);c.font='14px "Times New Roman","KaiTi",serif';if(!rows.length){c.fillStyle='#777268';c.fillText('本层暂无正式输入／输出',30,55);return}const units=d.visible_units??[],values=rows.flatMap(r=>[+r.p1,+r.p2]);let lo=Math.min(...values),hi=Math.max(...values),pad=(hi-lo||1)*.12;lo-=pad;hi+=pad;const left=82,right=22,top=42,bottom=40,x=i=>left+i*(w-left-right)/rows.length,y=p=>top+(hi-p)*(h-top-bottom)/(hi-lo),first=rows[0].idx;function line(x1,y1,x2,y2,color,width,dash=[]){c.beginPath();c.setLineDash(dash);c.strokeStyle=color;c.lineWidth=width;c.moveTo(x1,y1);c.lineTo(x2,y2);c.stroke();c.setLineDash([])}for(let i=0;i<=4;i++){const v=hi-i*(hi-lo)/4;line(left,y(v),w-right,y(v),'#ded8cc',1);c.fillStyle='#777268';c.fillText(fmt(v),4,y(v)+5)}c.save();c.beginPath();c.rect(left,top,w-left-right,h-top-bottom);c.clip();for(const u of units){const a=Math.max(u.start_seg_idx,first)-first,b=Math.min(u.end_seg_idx,rows.at(-1).idx)-first+1;c.fillStyle=u.unit_type==='boundary_pending'?'#e5ad4838':'#43846212';c.fillRect(x(a),top,x(b)-x(a),h-top-bottom);line(x(a),top,x(a),h-bottom,'#c4bba7',1,[3,4])}rows.forEach((r,i)=>line(x(i),y(+r.p1),x(i+1),y(+r.p2),r.direction==='up'?'#b43b35':'#36776a',1.5));for(const u of units){const color=u.unit_type==='boundary_pending'?'#c27a13':'#276e58';line(x(u.start_seg_idx-first),y(u.start_price),x(u.end_seg_idx-first+1),y(u.end_price),color,3,u.unit_type==='boundary_pending'?[7,5]:[])}c.restore();units.slice(-5).forEach((u,i)=>{c.fillStyle=u.unit_type==='boundary_pending'?'#ad6810':'#276e58';const px=Math.min(w-155,Math.max(left,x(u.start_seg_idx-first)));c.fillText(`${kind(u)} ${u.start_seg_idx}–${u.end_seg_idx}`,px,18+(i%2)*18)});c.fillStyle='#777268';const step=Math.max(1,Math.ceil(rows.length/9));rows.forEach((r,i)=>{if(i%step===0)c.fillText(r.idx,x(i),h-13)});c.fillText(rows.at(-1).idx,w-right-26,h-13)}
function render(level){selected=level;document.querySelectorAll('[data-level]').forEach(b=>b.classList.toggle('active',b.dataset.level===level));const d=D.levels[level],exec=d.mode==='execution';$('levelTitle').textContent=level+(exec?' · 尾部走势':' · 正式输出');$('chartNote').textContent=`显示 ${d.window_start_idx??'—'}–${d.window_end_idx??'—'}，共 ${d.window_count} 根；当层共 ${d.total_segment_count} 根。`;$('walks').innerHTML=exec?table(d.last_complete_walks):'<p class="muted">L4 为正式输出终点。</p>';$('tail').innerHTML=exec?table(d.trailing_units):'<p class="muted">不运行 L4→L5。</p>';const audit=d.audit?.fail_count;$('validation').innerHTML=`<b class="${D.validation_passed?'ok':'bad'}">走势契约：${D.contract_passed?'通过':'未通过'}；MT5 JSON：${D.mt5_json?.passed?'通过':'未通过'}</b> · 走势 ${D.contract_error_count} 错误 · MT5 ${D.mt5_json?.error_count??'—'} 错误`+(exec?`<p>本层审计：${audit==null?'无输入，未执行':audit+' 失败'}；覆盖：${d.coverage.exact_once?'逐根恰好一次':'失败'}。发展中${d.pending_projection?.not_projected?'未向上投影':'投影检查异常'}。</p>`:'<p>L4 仅显示正式输出。</p>');draw()}
document.querySelectorAll('[data-level]').forEach(b=>b.onclick=()=>render(b.dataset.level));window.addEventListener('resize',draw);render('L0');
</script></html>"""
    return template.replace("__DATA__", _js_payload(data))


def _unit_text(units: Sequence[Mapping[str, Any]]) -> str:
    if not units:
        return "无"
    return "；".join(
        f"{row.get('start_seg_idx')}–{row.get('end_seg_idx')} {row.get('direction')} ({row.get('audit_status')})"
        for row in units
    )


def render_index_html(summary: Mapping[str, Any]) -> str:
    rows = []
    for result in summary.get("results") or []:
        stub = str(result.get("stub") or "")
        link = f"evidence/{stub}/tail.html"
        counts = result.get("level_counts") or {}
        forming = result.get("forming") or {}
        status = str(result.get("status") or "failed")
        rows.append(
            "<tr>"
            f"<td><a href='{html.escape(link)}'>{html.escape(str(result.get('symbol') or stub))}</a></td>"
            f"<td class='{'ok' if status == 'ready' else 'bad'}'>{html.escape(status)}</td>"
            f"<td>{' / '.join(str(counts.get(level, '—')) for level in LEVELS)}</td>"
            f"<td>{html.escape('；'.join(f'{level}: {_unit_text(forming.get(level) or [])}' for level in EXECUTION_LEVELS))}</td>"
            f"<td>{html.escape(str(result.get('elapsed_seconds') or '—'))}</td>"
            "</tr>"
        )
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>五品种 · 完整走势与生成中尾部</title><style>body{{margin:0;background:#f5f1e8;color:#24231f;font-family:"Times New Roman","KaiTi",serif}}main{{max-width:1280px;margin:auto;padding:28px}}.card{{background:#fffdf8;border:1px solid #d9d1c2;border-radius:12px;padding:18px;margin:16px 0}}table{{width:100%;border-collapse:collapse}}th,td{{padding:9px;border-bottom:1px solid #d9d1c2;text-align:left;vertical-align:top}}th{{color:#6d685d}}a{{color:#185f85}}.ok{{color:#2d745a}}.bad{{color:#a94442}}code{{overflow-wrap:anywhere}}</style></head><body><main><h1>五品种 · 最右侧完整走势 + 生成中</h1><p>仅使用指定的 5 份最新 200 根保存 L0 seg 样本。各品种页面可切换 L0–L3 执行层；L4 仅显示正式输出。已在本地生成并校验 MT5 格式 JSON，未读取新行情，未写入终端目录。</p><section class="card"><p><b>规则：</b><code>{html.escape(str(summary.get('rule_version') or ''))}</code></p><p><b>算法指纹：</b><code>{html.escape(str(summary.get('algorithm_revision') or ''))}</code></p><p><b>结果：</b>{summary.get('ready_count',0)} / {summary.get('symbol_count',0)} ready</p><p><b>MT5 JSON：</b>{summary.get('mt5_json_official_file_count',0)} 个官方文件；契约 {'通过' if summary.get('mt5_json_contract_passed') else '未通过'}（<a href="mt5_contract.json">查看验收</a>）</p></section><section class="card"><table><thead><tr><th>品种</th><th>状态</th><th>L0 / L1 / L2 / L3 / L4</th><th>最后完整走势后的正式尾部</th><th>秒</th></tr></thead><tbody>{''.join(rows)}</tbody></table></section></main></body></html>"""


def _validate_local_mt5_json(output_root: Path, stub: str) -> dict[str, Any]:
    mt5_dir = output_root / "mt5_json"
    errors, summary = validate_mt5_output_contract(
        mt5_dir,
        [stub],
        profile="sidepath",
    )
    files = list(expected_mt5_output_files("sidepath", stub=stub))
    return {
        "schema_version": "v24_local_mt5_json_validation_v1",
        "passed": not errors,
        "error_count": len(errors),
        "errors": errors,
        "directory": str(mt5_dir),
        "official_file_count": len(files),
        "official_files": files,
        "contract_summary": summary,
    }


def _attach_validation(
    data: dict[str, Any],
    contract: Mapping[str, Any],
    mt5_validation: Mapping[str, Any],
) -> None:
    data["contract_passed"] = bool(contract.get("passed"))
    data["contract_error_count"] = len(contract.get("errors") or [])
    data["contract_errors"] = list(contract.get("errors") or [])
    data["mt5_json"] = dict(mt5_validation)
    data["validation_passed"] = (
        data["contract_passed"]
        and not data["contract_errors"]
        and bool(mt5_validation.get("passed"))
        and not list(mt5_validation.get("errors") or [])
        and all(
            value == 0
            or (
                value is None
                and data["levels"][level].get("execution_status") == "not_run"
                and data["levels"][level].get("total_segment_count") == 0
            )
            for level, value in data["audit_failures"].items()
        )
        and all(
            data["levels"][level]["coverage"]["exact_once"]
            for level in EXECUTION_LEVELS
        )
        and all(
            data["levels"][level]["pending_projection"]["not_projected"]
            for level in EXECUTION_LEVELS
        )
    )


def _result_from_tail(
    data: Mapping[str, Any], *, stub: str, input_path: Path, elapsed: float
) -> dict[str, Any]:
    levels = data.get("levels") or {}
    return {
        "schema_version": "v24_right_edge_tail_result_v1",
        "symbol": data.get("symbol"),
        "stub": stub,
        "status": "ready" if data.get("validation_passed") else "blocked_by_contract",
        "input": str(input_path),
        "input_count": (data.get("input") or {}).get("count"),
        "input_sha256": (data.get("input") or {}).get("sha256"),
        "rule_version": data.get("rule_version"),
        "algorithm_revision": data.get("algorithm_revision"),
        "contract_passed": data.get("contract_passed"),
        "contract_error_count": data.get("contract_error_count"),
        "mt5_contract_passed": (data.get("mt5_json") or {}).get("passed"),
        "mt5_contract_error_count": (data.get("mt5_json") or {}).get("error_count"),
        "mt5_official_file_count": (data.get("mt5_json") or {}).get("official_file_count"),
        "audit_failures": data.get("audit_failures"),
        "level_counts": {level: (levels.get(level) or {}).get("total_segment_count") for level in LEVELS},
        "forming": {level: (levels.get(level) or {}).get("trailing_units", []) for level in EXECUTION_LEVELS},
        "coverage": {level: (levels.get(level) or {}).get("coverage") for level in EXECUTION_LEVELS},
        "elapsed_seconds": round(elapsed, 3),
        "files": {
            "bundle": "bundle.json",
            "analysis_report": "analysis_report.json",
            "contract": "contract.json",
            "mt5_contract": "mt5_contract.json",
            "mt5_json_directory": "../../mt5_json",
            "input": "input.json",
            "tail_data": "tail_data.json",
            "tail_html": "tail.html",
        },
    }


def run_one(
    input_path: Path,
    *,
    output_root: Path,
    window: int,
    limit: int,
    expected_revision: str,
) -> dict[str, Any]:
    started = time.perf_counter()
    stub = input_path.parent.name
    output_dir = output_root / "evidence" / stub
    output_dir.mkdir(parents=True, exist_ok=True)
    symbol, base_level, rows, sample_payload = _prepare_sample(input_path, limit=limit)
    sample_input_path = output_dir / "input.json"
    _write_json(sample_input_path, sample_payload)
    input_hash = _sha256(sample_input_path)
    print(json.dumps({"phase": "start", "symbol": symbol, "input_count": len(rows), "source_original_range": sample_payload["sampling"]["source_original_range"]}, ensure_ascii=False), flush=True)
    outcome = build_authoritative_sidepath_outcome(
        rows,
        symbol=symbol,
        base_level=base_level,
        force_full=True,
    )
    if sidepath_algorithm_revision() != expected_revision:
        raise RuntimeError("algorithm revision changed during recompute")
    bundle = outcome["bundle"]
    report = outcome["report"]
    contract = validate_l0_to_l4_sidepath_bundle(bundle)
    if not contract.get("passed") or contract.get("errors"):
        raise RuntimeError(
            f"sidepath bundle contract failed before MT5 JSON generation: {contract.get('errors') or []}"
        )
    write_l0_to_l4_delivery(
        bundle,
        output_dir=output_root / "mt5_json",
        stub=stub,
        write_full=False,
    )
    mt5_validation = _validate_local_mt5_json(output_root, stub)
    _write_json(output_dir / "mt5_contract.json", mt5_validation)
    data = extract_tail_data(
        bundle,
        input_count=len(rows),
        input_sha256=input_hash,
        window=window,
    )
    data["stub"] = stub
    _attach_validation(data, contract, mt5_validation)
    _write_json(output_dir / "bundle.json", bundle)
    _write_json(output_dir / "analysis_report.json", report)
    _write_json(output_dir / "contract.json", contract)
    data["sampling"] = sample_payload["sampling"]
    del outcome, bundle, report, rows
    gc.collect()
    _write_json(output_dir / "tail_data.json", data)
    _write_text(output_dir / "tail.html", render_symbol_html(data))
    result = _result_from_tail(
        data,
        stub=stub,
        input_path=input_path,
        elapsed=time.perf_counter() - started,
    )
    _write_json(output_dir / "result.json", result)
    print(json.dumps({"phase": "done", "symbol": symbol, "status": result["status"], "level_counts": result["level_counts"], "elapsed_seconds": result["elapsed_seconds"]}, ensure_ascii=False), flush=True)
    return result


def render_one(
    input_path: Path,
    *,
    output_root: Path,
    window: int,
    limit: int,
) -> dict[str, Any]:
    started = time.perf_counter()
    stub = input_path.parent.name
    output_dir = output_root / "evidence" / stub
    bundle_path = output_dir / "bundle.json"
    contract_path = output_dir / "contract.json"
    if not bundle_path.is_file() or not contract_path.is_file():
        raise FileNotFoundError(f"render-only result is incomplete: {output_dir}")
    bundle = _load_json(bundle_path)
    current_revision = sidepath_algorithm_revision()
    bundle_revision = str((bundle.get("manifest") or {}).get("algorithm_revision") or "")
    if bundle_revision != current_revision:
        raise RuntimeError(
            f"existing bundle algorithm revision is stale: {bundle_revision} != {current_revision}"
        )
    contract = validate_l0_to_l4_sidepath_bundle(bundle)
    if not contract.get("passed") or contract.get("errors"):
        raise RuntimeError(
            f"stored sidepath bundle contract failed before MT5 JSON generation: {contract.get('errors') or []}"
        )
    _write_json(contract_path, contract)
    write_l0_to_l4_delivery(
        bundle,
        output_dir=output_root / "mt5_json",
        stub=stub,
        write_full=False,
    )
    mt5_validation = _validate_local_mt5_json(output_root, stub)
    _write_json(output_dir / "mt5_contract.json", mt5_validation)
    sample_input_path = output_dir / "input.json"
    input_hash = _sha256(sample_input_path)
    payload = _load_json(sample_input_path)
    rows = payload.get("segments") or []
    data = extract_tail_data(
        bundle,
        input_count=len(rows),
        input_sha256=input_hash,
        window=window,
    )
    data["stub"] = stub
    _attach_validation(data, contract, mt5_validation)
    data["sampling"] = dict(payload.get("sampling") or {})
    del bundle, payload, rows
    gc.collect()
    _write_json(output_dir / "tail_data.json", data)
    _write_text(output_dir / "tail.html", render_symbol_html(data))
    result = _result_from_tail(
        data,
        stub=stub,
        input_path=input_path,
        elapsed=time.perf_counter() - started,
    )
    result["render_only"] = True
    _write_json(output_dir / "result.json", result)
    return result


def _resolve_stubs(values: Sequence[str] | None) -> list[str]:
    if not values:
        return list(DEFAULT_STUBS)
    selected: list[str] = []
    for raw in values:
        token = raw.strip()
        stub = ALIASES.get(token.lower(), token)
        if stub not in DEFAULT_STUBS:
            choices = ", ".join(DEFAULT_STUBS)
            raise ValueError(f"unsupported symbol {raw!r}; choose one of: {choices}")
        if stub not in selected:
            selected.append(stub)
    return selected


def write_index(
    results: Sequence[Mapping[str, Any]],
    *,
    output_root: Path,
    input_root: Path,
    expected_revision: str,
    elapsed: float,
) -> dict[str, Any]:
    rule_versions = {str(row.get("rule_version") or "") for row in results if row.get("rule_version")}
    revisions = {str(row.get("algorithm_revision") or "") for row in results if row.get("algorithm_revision")}
    selected_stubs = [str(row.get("stub") or "") for row in results if row.get("stub")]
    mt5_errors, mt5_contract = validate_mt5_output_contract(
        output_root / "mt5_json",
        selected_stubs,
        profile="sidepath",
    )
    mt5_validation = {
        "schema_version": "v24_local_mt5_json_batch_validation_v1",
        "passed": not mt5_errors and len(selected_stubs) == len(results),
        "error_count": len(mt5_errors),
        "errors": mt5_errors,
        "directory": str(output_root / "mt5_json"),
        "official_file_count": len(selected_stubs)
        * len(expected_mt5_output_files("sidepath")),
        "contract_summary": mt5_contract,
    }
    _write_json(output_root / "mt5_contract.json", mt5_validation)
    summary = {
        "schema_version": "v24_right_edge_tail_batch_v1",
        "created_at_utc": _utc_now(),
        "status": "complete" if results and all(row.get("status") == "ready" for row in results) else "partial",
        "source_kind": "five selected latest-200 saved L0 segment samples, not OHLC",
        "input_root": str(input_root),
        "output_root": str(output_root),
        "symbol_count": len(results),
        "ready_count": sum(row.get("status") == "ready" for row in results),
        "failed_count": sum(row.get("status") != "ready" for row in results),
        "rule_version": next(iter(rule_versions)) if len(rule_versions) == 1 else sorted(rule_versions),
        "algorithm_revision": next(iter(revisions)) if len(revisions) == 1 else (sorted(revisions) or expected_revision),
        "selected_stubs": selected_stubs,
        "mt5_json_contract_passed": mt5_validation["passed"],
        "mt5_json_contract_error_count": mt5_validation["error_count"],
        "mt5_json_official_file_count": mt5_validation["official_file_count"],
        "mt5_json_directory": mt5_validation["directory"],
        "elapsed_seconds": round(elapsed, 3),
        "results": list(results),
        "notes": [
            "only the five selected saved inputs are included",
            "L0-L3 show formal complete walks and the trailing forming stage; L4 is output only",
            "sample-local indices are separate from saved full-history source indices",
            "MT5-format JSON is generated locally and validated as one 12-file transaction per symbol",
            "no files are published to the MT5 terminal directory",
        ],
    }
    _write_json(output_root / "summary.json", summary)
    _write_json(output_root / "manifest.json", summary)
    _write_text(output_root / "report.html", render_index_html(summary))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", action="append", help="one of the five symbols or its saved-input stub; repeatable")
    parser.add_argument("--input-root", type=Path, default=DEFAULT_INPUT_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--window", type=int, default=80, help="formal segments shown per level")
    parser.add_argument("--limit", type=int, default=200, help="latest saved L0 segments per symbol")
    parser.add_argument("--render-only", action="store_true", help="rebuild tail JSON/HTML from existing bundle and contract")
    parser.add_argument("--skip-index", action="store_true", help="write only the selected symbol folders; useful for parallel workers")
    args = parser.parse_args()
    if args.window < 10:
        parser.error("--window must be at least 10")
    if args.limit < 10:
        parser.error("--limit must be at least 10")
    input_root = args.input_root.resolve()
    output_root = args.output_root.resolve()
    try:
        stubs = _resolve_stubs(args.symbol)
    except ValueError as exc:
        parser.error(str(exc))
    inputs = [input_root / stub / "input.json" for stub in stubs]
    missing = [str(path) for path in inputs if not path.is_file()]
    if missing:
        parser.error("missing input files: " + ", ".join(missing))
    output_root.mkdir(parents=True, exist_ok=True)
    expected_revision = sidepath_algorithm_revision()
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    failed = False
    for input_path in inputs:
        try:
            function = render_one if args.render_only else run_one
            result = function(
                input_path,
                output_root=output_root,
                window=args.window,
                limit=args.limit,
                **({} if args.render_only else {"expected_revision": expected_revision}),
            )
        except Exception as exc:  # keep the other four independent
            failed = True
            stub = input_path.parent.name
            result = {
                "schema_version": "v24_right_edge_tail_result_v1",
                "symbol": stub.removesuffix("_KL_TYPE_K_1M"),
                "stub": stub,
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
                "algorithm_revision": expected_revision,
            }
            _write_json(output_root / "evidence" / stub / "result.json", result)
            print(json.dumps({"phase": "failed", "symbol": result["symbol"], "error": result["error"]}, ensure_ascii=False), flush=True)
        results.append(result)
    if not args.skip_index:
        write_index(
            results,
            output_root=output_root,
            input_root=input_root,
            expected_revision=expected_revision,
            elapsed=time.perf_counter() - started,
        )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
