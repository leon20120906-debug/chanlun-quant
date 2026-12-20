#!/usr/bin/env python3
"""Offline review of the current engine (optional ver8 compatibility)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'delivery/src'))


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    temporary.replace(path)


def load_source(path: Path) -> tuple[list[dict[str, Any]], str, str]:
    obj = json.loads(path.read_text(encoding='utf-8-sig'))
    if isinstance(obj, list):
        return obj, '', '1M'
    if isinstance(obj, dict):
        for key in ('root_l0_segments', 'segments', 'l0_segments'):
            if isinstance(obj.get(key), list):
                return obj[key], str(obj.get('symbol') or ''), str(obj.get('base_level') or '1M')
    raise ValueError('Expected a segment array or root_l0_segments/segments/l0_segments field')


def comparison(units: list[dict[str, Any]], reference_file: Path) -> dict[str, Any]:
    # This function is called only AFTER classification has finished.
    ref = json.loads(reference_file.read_text(encoding='utf-8-sig'))
    intervals = ref['confirmed_intervals']
    selected = [(int(u['start_seg_idx']), int(u['end_seg_idx'])) for u in units if u['unit_type'] == 'walk']
    def scoped(ranges):
        return {(a,b) for a,b in ranges if any(lo <= b <= hi for lo,hi in intervals)}
    target = scoped([(r['start'],r['end']) for r in ref['manual_ranges']])
    baseline = scoped([(r['start'],r['end']) for r in ref['ver8_ranges'] if r['unit_type']=='walk'])
    new = scoped(selected)
    tb,nb,bb = {b for a,b in target},{b for a,b in new},{b for a,b in baseline}
    return {
        'metric_scope':'end_index_inside_confirmed_intervals_including_right_edge',
        'confirmed_intervals':intervals,'manual_ranges':len(target),
        'ver8_walk_ranges':len(baseline),'current_walk_ranges':len(new),
        'ver8_exact_ranges':len(target & baseline),'current_exact_ranges':len(target & new),
        'ver8_common_endpoints':len(tb & bb),'current_common_endpoints':len(tb & nb),
        'new_exact_ranges':sorted((target & new)-baseline),
        'lost_exact_ranges':sorted((target & baseline)-new),
        'manual_labels_used_for_generation':False,
        'warning':'Old human labels are diagnostic; V9 minimum-cut preference can intentionally differ.',
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=ROOT/'delivery/tests/fixtures/v70_earlier_extreme_gold_pressure.json')
    parser.add_argument('--output-dir', type=Path, default=ROOT/'var/ver9_review')
    parser.add_argument('--ruleset', choices=('ver9','ver8'), default='ver9')
    parser.add_argument('--endpoint-policy', choices=('legacy_compatible','strict'), default='legacy_compatible')
    parser.add_argument('--mode', choices=('l0','full'), default='l0')
    parser.add_argument('--from-history-start', action='store_true',
                        help='Replay a complete source history from segment 1 as a fresh full calculation')
    parser.add_argument('--compare-reference', type=Path)
    parser.add_argument('--prefix', type=int, help='Use only this many source atoms, preserving original confirmation flags')
    parser.add_argument('--save-full-report', action='store_true', help='Write the potentially large complete analysis report')
    args = parser.parse_args(argv)
    if args.from_history_start and args.mode != 'full':
        parser.error('--from-history-start requires --mode full')
    os.environ['CHAN_L0_RULESET'] = args.ruleset
    os.environ['CHAN_L0_ENDPOINT_POLICY'] = args.endpoint_policy
    try:
        rows, source_symbol, base_level = load_source(args.input)
        symbol = source_symbol or ('offline' if args.from_history_start else 'XAUUSD')
        if args.prefix is not None:
            if args.prefix < 0: raise ValueError('--prefix must be nonnegative')
            rows = rows[:args.prefix]
        if args.from_history_start:
            if not rows or any(
                not isinstance(row, dict) or row.get('idx') != index
                or not row.get('t1') or not row.get('t2') or type(row.get('is_sure')) is not bool
                or any(row.get(field) is None for field in ('p1', 'p2', 'low', 'high'))
                or not (row.get('direction') or row.get('dir'))
                for index, row in enumerate(rows, 1)
            ):
                raise ValueError('A fresh history needs consecutive original source segments from 1 with explicit geometry, direction and confirmation')
        started = perf_counter()
        from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_same_level_walks
        from chan_recursive_engine.pipeline.final_walk_repair import repair_final_same_level_walks
        from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
        contract = None
        if args.mode == 'full':
            from chan_recursive_engine.production_api import build_authoritative_sidepath_outcome
            from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle
            from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization
            scope = use_cold_full_initialization(enabled=True) if args.from_history_start else nullcontext()
            with scope:
                outcome = build_authoritative_sidepath_outcome(rows, symbol=symbol, base_level=base_level, force_full=True)
            report = outcome['report']
            entry = next(e for e in report['levels'] if e['level']=='L0')
            payload = entry['payload']
            audit = (payload.get('fallback_repair') or {}).get('after_audit',{})
            units = payload['final_units']
            contract = validate_l0_to_l4_sidepath_bundle(outcome['bundle'])
            write_json(args.output_dir/'contract_validation.json',contract)
            write_json(args.output_dir/'recursive_summary.json',[
                {'level':e['level'],'input_count':e['input_segment_count'],'formal_output_count':e['output_segment_count'],
                 'validation':e['validation']} for e in report['levels']])
            if args.save_full_report:write_json(args.output_dir/'analysis_report.json',report)
        else:
            payload = classify_l0_same_level_walks(rows,symbol=symbol,base_level='L0')
            repaired = repair_final_same_level_walks(payload)
            units = repaired['final_units']
            audit = repaired['after_audit']
            if args.save_full_report:write_json(args.output_dir/'l0_payload.json',payload)
        slim = []
        for unit in units:
            keep=('final_unit_id','start_seg_idx','end_seg_idx','segment_count','direction','unit_type','source_layer',
                  'partition_profile','partition_endpoint_status','is_sure','decision_asof_seg_idx','unresolved_reason',
                  'boundary_pending_reason','recursive_projection_blocked')
            slim.append({k:unit[k] for k in keep if k in unit})
        write_json(args.output_dir/'l0_partition.json',slim)
        flat=[int(i) for u in units for i in u.get('segment_indices',[])]
        # The authoritative pipeline renumbers input segments locally. The
        # bundle contract independently validates full source provenance.
        if args.mode == 'full':
            input_indices=[int(r['idx']) for r in payload['segments']]
        else:
            input_indices=[int(r.get('idx',i)) for i,r in enumerate(rows,1)]
        counts=Counter(u['unit_type'] for u in units)
        from chan_recursive_engine._release import PROJECT_VERSION
        summary={
            'project_version':PROJECT_VERSION,'rule_version':payload.get('rule_version'),
            'ruleset':args.ruleset,'endpoint_policy':args.endpoint_policy,'mode':args.mode,
            'input_segment_count':len(rows),'source_file_sha256':hashlib.sha256(args.input.read_bytes()).hexdigest(),
            'algorithm_revision':sidepath_algorithm_revision(),'unit_type_counts':dict(counts),
            'exact_once_coverage':len(input_indices)==len(rows) and flat==sorted(input_indices),'l0_audit':audit,
            'whole_priority_diagnostics':payload.get('whole_priority_diagnostics',{}),
            'elapsed_seconds':round(perf_counter()-started,3),'contract_validation':contract,
        }
        valid = (
            summary['exact_once_coverage'] and not audit.get('fail_count') and not counts['residual']
            and (contract is None or contract['passed'])
        )
        if args.from_history_start:
            summary['source_scope'] = 'caller_declared_full_history_from_first_segment'
            if valid:
                write_json(args.output_dir/'l1_lines.json', outcome['bundle']['mt5_segments_by_level']['L1'])
        if args.compare_reference:
            summary['manual_comparison']=comparison(units,args.compare_reference)
        write_json(args.output_dir/'summary.json',summary)
        print(json.dumps({k:v for k,v in summary.items() if k not in {'whole_priority_diagnostics','manual_comparison'}},ensure_ascii=False,indent=2))
        print(f"Saved: {args.output_dir.resolve()}")
        return 0 if valid else 2
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(f'{type(exc).__name__}: {exc}',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
