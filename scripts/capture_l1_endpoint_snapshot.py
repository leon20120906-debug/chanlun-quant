"""Offline formal-report capture for the L1 endpoint rule comparison."""
from pathlib import Path
import argparse,json,sys,time
ROOT=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser();p.add_argument('--source-root',type=Path,default=ROOT/'delivery/src');p.add_argument('--output',type=Path,required=True);p.add_argument('--cached-report',type=Path);a=p.parse_args()
sys.path.insert(0,str(a.source_root.resolve()))
from chan_recursive_engine.pipeline import same_level_delivery as sd
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle
f=ROOT/'delivery/tests/fixtures/ver9_xauusd_l0.json';raw=json.loads(f.read_text(encoding='utf-8'));a.output.mkdir(parents=True,exist_ok=True)
def save(name,obj): (a.output/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
original=sd.classify_l0_to_l4
reports=[]
def capture(rows,*args,**kwargs):
 r=original(rows,*args,**kwargs);reports.append(r);return r
sd.classify_l0_to_l4=capture
t=time.perf_counter();cached=json.loads(a.cached_report.read_text(encoding='utf-8')) if a.cached_report else None
bundle=sd.build_l0_to_l4_delivery(raw['segments'],symbol=raw['symbol'],base_level=raw['base_level'],report=cached)
save('formal_report.json',reports[-1] if reports else cached);save('bundle.json',bundle)
validation=validate_l0_to_l4_sidepath_bundle(bundle);save('contract_validation.json',validation)
summary={'algorithm_revision':sd.sidepath_algorithm_revision(),'elapsed_seconds':time.perf_counter()-t,'quality_gate':bundle['manifest']['quality_gate'],'contract_validation':validation,'input_count':len(raw['segments']),'formal_levels':[(e['level'],e['input_segment_count'],e['output_segment_count']) for e in reports[-1]['levels']]}
save('summary.json',summary);print(json.dumps(summary,ensure_ascii=False))
