"""Refresh V22 report metadata and HTML from saved results; never reclassify."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'delivery/src'), str(ROOT/'scripts')]
os.environ['CHAN_L0_RULESET'] = 'ver9'
os.environ['CHAN_L0_ENDPOINT_POLICY'] = 'legacy_compatible'
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
from tools.v22_batch_support import INPUT_ROOT, OUTPUT_ROOT, save_json, formal_audit_failures, bundle_counts, write_batch_reports
from tools.v22_report_rendering import render_symbol_html


def load(path: Path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def refresh_saved_result(path: Path, revision: str, input_root: Path) -> tuple[dict, dict | None]:
    result = load(path)
    if result.get('status') == 'failed':
        return result, None
    if result.get('algorithm_revision') != revision:
        raise ValueError(f'Algorithm revision mismatch: {path}')
    bundle = load(path.parent/'bundle.json')
    if bundle['manifest']['algorithm_revision'] != revision:
        raise ValueError(f'Bundle revision mismatch: {path}')
    audit = formal_audit_failures(bundle)
    counts, centers = bundle_counts(bundle)
    if result.get('level_counts') != counts or result.get('center_counts') != centers:
        raise ValueError(f'Saved segment/center counts disagree with bundle: {path}')
    contract = load(path.parent/'contract.json')
    stable_input = input_root / path.parent.name / 'input.json'
    saved_input = path.parent/'input.json'
    if hashlib.sha256(stable_input.read_bytes()).digest() != hashlib.sha256(saved_input.read_bytes()).digest():
        raise ValueError(f'Stable input differs from saved result input: {stable_input}')
    input_payload = load(stable_input)
    input_count = len(input_payload['segments'])
    if input_count != result['input_count']:
        raise ValueError(f'Input count mismatch: {stable_input}')
    result.update(
        input=str(stable_input.resolve()), audit_failures=audit,
        contract_passed=bool(contract.get('passed')),
        contract_error_count=len(contract.get('errors') or []),
        status='ready' if contract.get('passed') and not any(audit.values()) else 'blocked_by_contract',
    )
    chart = load(path.parent/'chart_data.json')
    chart['source_label'] = '保存全历史 L0 线段输入；V22 离线结果'
    chart['validation_note'] = 'V22 全量 L0→L4；原始输入不是 OHLC K 线。'
    chart['source_time_start'] = input_payload['segments'][0].get('t1')
    chart['source_time_end'] = input_payload['segments'][-1].get('t2')
    chart['selected_seg_count'] = input_count
    chart['all_seg_count'] = input_count
    chart['formal_audit_failures'] = audit
    return result, chart


def finalize(output_root: Path = OUTPUT_ROOT, input_root: Path = INPUT_ROOT) -> dict:
    revision = sidepath_algorithm_revision()
    paths = sorted((output_root/'evidence').glob('*/result.json'), key=lambda p: p.parent.name)
    if len(paths) != 18:
        raise ValueError(f'Expected 18 result.json files, found {len(paths)}')
    # Validate every saved bundle/input before writing updated metadata.
    refreshed = []
    for path in paths:
        result, chart = refresh_saved_result(path, revision, input_root)
        refreshed.append((path, result, chart))
    results = [item[1] for item in refreshed]
    for path, result, chart in refreshed:
        if chart is not None:
            html = render_symbol_html(chart)
            save_json(path.parent/'chart_data.json', chart)
            (path.parent/'partition.html').write_text(html, encoding='utf-8')
        save_json(path, result)
    return write_batch_reports(results, revision, RULE_VERSION, output_root, input_root)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-root', type=Path, default=OUTPUT_ROOT)
    parser.add_argument('--input-root', type=Path, default=INPUT_ROOT)
    args = parser.parse_args()
    batch = finalize(args.output_root.resolve(), args.input_root.resolve())
    print(json.dumps({key: batch[key] for key in ('symbol_count','ready_count','failed_count','algorithm_revision')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
