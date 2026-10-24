"""Shared V22 paths, audit extraction and batch report publication."""
from __future__ import annotations
import json
import os
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUT_ROOT = ROOT / 'data/v22/inputs'
OUTPUT_ROOT = ROOT / 'var/v22_full_18'
LEVELS = ('L0', 'L1', 'L2', 'L3', 'L4')
EXECUTION_LEVELS = LEVELS[:-1]


def save_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    os.replace(temp, path)


def formal_audit_failures(bundle: dict) -> dict[str, int]:
    """Read actual formal audits. Missing evidence must not become zero."""
    result = {}
    for run in bundle.get('manifest', {}).get('level_runs', []):
        level = run.get('level')
        if level not in EXECUTION_LEVELS or level in result:
            raise ValueError(f'Unexpected or duplicate formal audit level: {level}')
        value = (run.get('fallback_after') or {}).get('fail_count')
        if type(value) is not int or value < 0:
            raise ValueError(f'Missing or invalid formal audit fail_count for {level}')
        result[level] = value
    required = {'L0'} | {level for level in EXECUTION_LEVELS
                         if (bundle.get('levels', {}).get(level) or {}).get('segments')}
    if not required.issubset(result):
        raise ValueError('Missing formal audit evidence for populated execution levels')
    return result


def bundle_counts(bundle: dict) -> tuple[dict, dict]:
    levels = bundle['levels']
    counts = {level: len(levels[level]['segments']) for level in LEVELS}
    centers = {level: (bundle.get('mt5_centers_by_level') or {}).get(level, {}).get('center_count') for level in LEVELS}
    return counts, centers


def write_batch_reports(results: list[dict], revision: str, rule_version: str,
                        output_root: Path = OUTPUT_ROOT, input_root: Path = INPUT_ROOT,
                        elapsed_seconds: float | None = None) -> dict:
    """Used by both full generation and saved-result finalization."""
    from tools.v22_report_rendering import render_index_html
    ready = 0
    for row in results:
        if row.get('status') == 'ready':
            if row.get('algorithm_revision') != revision:
                raise ValueError(f'Algorithm revision mismatch: {row.get("symbol")}')
            audit = row.get('audit_failures') or {}
            required = {'L0'} | {level for level in EXECUTION_LEVELS if (row.get('level_counts') or {}).get(level)}
            if not required.issubset(audit) or not set(audit).issubset(EXECUTION_LEVELS) or any(type(v) is not int or v != 0 for v in audit.values()):
                raise ValueError(f'Missing or failed audit: {row.get("symbol")}')
            if row.get('contract_passed') is not True or row.get('contract_error_count') != 0:
                raise ValueError(f'Contract status mismatch: {row.get("symbol")}')
            ready += 1
    batch = {
        'status': 'complete' if ready == len(results) else 'partial',
        'report_title': f'{len(results)}品种 · V22 · 全历史 L0→L4',
        'report_blurb': '使用保存的全历史 L0 线段输入，按 V22 规则统一递归到 L4；输入不是原始 OHLC K 线。',
        'output_relpath': str(output_root),
        'source_root': str(input_root),
        'algorithm_revision': revision,
        'rule_version': rule_version,
        'symbol_count': len(results),
        'ready_count': ready,
        'failed_count': len(results) - ready,
        'results': results,
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
    }
    if elapsed_seconds is not None:
        batch['elapsed_seconds'] = elapsed_seconds
    html = render_index_html(batch)
    summary = {key: batch[key] for key in ('rule_version','algorithm_revision','symbol_count','ready_count','failed_count')}
    summary['symbols'] = [{key: row.get(key) for key in ('symbol','status','input_count','level_counts','center_counts','contract_error_count','audit_failures','elapsed_seconds')} for row in results]
    save_json(output_root / 'report.json', batch)
    save_json(output_root / 'manifest.json', batch)
    save_json(output_root / 'summary.json', summary)
    path = output_root / 'report.html'
    temp = path.with_name(f'.report.{os.getpid()}.tmp')
    temp.write_text(html, encoding='utf-8')
    os.replace(temp, path)
    return batch
