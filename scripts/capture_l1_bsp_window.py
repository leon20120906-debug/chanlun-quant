"""Capture a bounded actual L1 seven-atom window with a specified source version."""
from pathlib import Path
import sys,json,argparse
ROOT=Path(__file__).resolve().parents[1];p=argparse.ArgumentParser();p.add_argument('--source-root',type=Path,default=ROOT/'delivery/src');p.add_argument('--output',type=Path,required=True);args=p.parse_args();sys.path.insert(0,str(args.source_root.resolve()))
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
raw=json.loads((ROOT/'var/ver9_l1_paired_members_delivery/after/formal_report.json').read_text(encoding='utf-8'));source=next(x for x in raw['levels'] if x['level']=='L0')['formal_next_segments'];rows=[]
for row in source:
 if 46<=row['idx']<=52:
  value=dict(row);value['source_plot_seg_idx']=row['idx'];value['idx']=row['idx']-45;rows.append(value)
result=_classify_recursive_level(rows,symbol='XAUUSD',level_name='L1')
args.output.mkdir(parents=True,exist_ok=True)
record={'algorithm_revision':sidepath_algorithm_revision(),'input_scope':'isolated fixed seven-seg window, displayed ids 46-52 rebased to 1-7; not full-snapshot partition','input_rows':rows,'result':result}
(args.output/'window.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'algorithm_revision':record['algorithm_revision'],'units':[(u['start_seg_idx']+45,u['end_seg_idx']+45,u['unit_type']) for u in result['payload']['final_units']],'formal_projection_count':len(result['formal_next_segments'])},ensure_ascii=False))
