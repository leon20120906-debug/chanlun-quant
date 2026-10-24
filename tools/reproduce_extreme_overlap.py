"""Offline reproduction against the code in THIS package; never calls MT5.
Run from the package root:
    python -B tools/reproduce_extreme_overlap.py --output reproduced_extreme_overlap/fixed
    python -B tools/reproduce_extreme_overlap.py --output reproduced_extreme_overlap/full --mode full
"""
from __future__ import annotations
import argparse, hashlib, json, os, sys, time
from pathlib import Path
from collections import Counter
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'delivery/src'))
os.environ['CHAN_L0_RULESET'] = 'ver9'
os.environ['CHAN_L0_ENDPOINT_POLICY'] = 'legacy_compatible'

def write(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding='utf-8')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=ROOT/'delivery/tests/fixtures/ver9_xauusd_l0.json')
    parser.add_argument('--output', type=Path, default=ROOT/'reproduced_extreme_overlap')
    parser.add_argument('--limit', type=int, default=0)
    parser.add_argument('--full', action='store_true', help='Compatibility alias for --mode full')
    parser.add_argument('--mode', choices=['fixed','full'], default='fixed')
    parser.add_argument('--level', choices=['L0','L1','L2','L3','L4'], default='L0')
    args=parser.parse_args()
    args.full = args.full or args.mode == 'full'
    raw=args.input.read_bytes(); data=json.loads(raw); rows=data['segments']
    if args.limit: rows=rows[:args.limit]
    args.output.mkdir(parents=True,exist_ok=True)
    from chan_recursive_engine.pipeline.l0_whole_priority import classify_l0_whole_priority, RULE_VERSION
    from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
    started=time.perf_counter()
    print('START',RULE_VERSION,'rows',len(rows),'full',args.full,flush=True)
    provenance={'rule_version':RULE_VERSION,'input_sha256':hashlib.sha256(raw).hexdigest(), 'input_count':len(rows),'input_file':str(args.input),'mode':'full_L0_to_L4' if args.full else 'fixed_'+args.level, 'source_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [ROOT/'delivery/src/chan_recursive_engine/pipeline/l0_whole_priority.py',ROOT/'delivery/src/chan_recursive_engine/pipeline/final_walk_audit.py', ROOT/'delivery/src/chan_recursive_engine/pipeline/l0_movement_classifier.py', ROOT/'delivery/src/chan_recursive_engine/pipeline/l0_third_bsp.py', ROOT/'delivery/src/chan_recursive_engine/pipeline/l0_role_prefix.py', ROOT/'delivery/src/chan_recursive_engine/pipeline/l0_extreme_seg_guard.py']}}
    if args.full:
        from chan_recursive_engine.production_api import build_authoritative_sidepath_outcome
        from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle
        outcome=build_authoritative_sidepath_outcome(rows,symbol=data.get('symbol','XAUUSD'),base_level=data.get('base_level','1M'),force_full=True)
        bundle=outcome['bundle']; contract=validate_l0_to_l4_sidepath_bundle(bundle)
        write(args.output/'bundle.json',bundle)
        write(args.output/'contract.json',contract)
        provenance.update(level_counts={k:len(v.get('segments',[])) for k,v in bundle['levels'].items()},quality_gate=bundle['manifest']['quality_gate'],level_runs=[{'level':v['level'],'input_segment_count':v['input_segment_count'],'output_segment_count':v['output_segment_count'],'validation':v['validation'],'audit':{k:q for k,q in v.get('fallback_after',{}).items() if k.endswith('count')},'failed_units':v.get('fallback_after',{}).get('failed_units',[])} for v in bundle['manifest'].get('level_runs',[])],contract_passed=contract['passed'],contract_error_count=len(contract.get('errors',[])))
    else:
        payload=classify_l0_whole_priority(rows,symbol=data.get('symbol','XAUUSD'),base_level=args.level)
        write(args.output/'payload.json',payload)
        print('CLASSIFIED',round(time.perf_counter()-started,3),flush=True)
        audit=audit_final_same_level_walks(payload); write(args.output/'audit.json',audit)
        units=payload['final_units']; walks=[u for u in units if u['unit_type']=='walk']
        endpoints=Counter(u.get('partition_endpoint_status','') for u in walks if u['segment_count']>=5)
        provenance.update(left_boundary_anchor=payload.get('whole_priority_diagnostics',{}).get('left_boundary_anchor'),walks=len(walks),three_seg_walks=sum(u['segment_count']==3 for u in walks),length_distribution=dict(sorted(Counter(u['segment_count'] for u in walks).items())),long_endpoint_statuses=dict(endpoints),nonwalks=[{k:u.get(k) for k in ['unit_type','start_seg_idx','end_seg_idx','segment_count','reason','hard_structure_violations']} for u in units if u['unit_type']!='walk'],audit={k:v for k,v in audit.items() if k.endswith('count')},validation=payload['validation'],objective=payload.get('whole_priority_diagnostics',{}).get('objective',{}))
    provenance['elapsed_seconds']=round(time.perf_counter()-started,3)
    write(args.output/'summary.json',provenance)
    print(json.dumps({k:v for k,v in provenance.items() if k not in {'level_runs','validation','source_sha256'}},ensure_ascii=False,default=str),flush=True)
if __name__=='__main__': main()
