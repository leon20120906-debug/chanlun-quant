"""Run the real offline full builder and retain its admitted root graph for diagnosis."""
from __future__ import annotations
import argparse,contextlib,json,sys,threading,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'delivery/src'))
from run_ver9_review import main as review_main
from chan_recursive_engine.pipeline import l0_whole_priority as wp
from chan_recursive_engine import production_api

def dump(path,obj):
 path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,default=str),encoding='utf-8');tmp.replace(path)

def main():
 p=argparse.ArgumentParser();p.add_argument('--input',type=Path,required=True);p.add_argument('--output-dir',type=Path,required=True);p.add_argument('--skip-analysis',action='store_true');a=p.parse_args();a.output_dir.mkdir(parents=True,exist_ok=True)
 started=time.perf_counter();cpu=time.process_time();state={'phase':'starting','graph_calls':0,'completed_graph_calls':0,'largest_graph_segments':0};done=threading.Event();main_thread=threading.get_ident()
 def progress():
  while not done.wait(10):
   snapshot=dict(state);snapshot.update(elapsed_seconds=round(time.perf_counter()-started,2),cpu_seconds=round(time.process_time()-cpu,2))
   frame=sys._current_frames().get(main_thread);stack=[]
   while frame is not None and len(stack)<8:
    stack.append({'file':frame.f_code.co_filename,'line':frame.f_lineno,'function':frame.f_code.co_name});frame=frame.f_back
   snapshot['stack']=stack;dump(a.output_dir/'progress.json',snapshot)
 thread=threading.Thread(target=progress,daemon=True);thread.start();original=wp.build_candidates;graphs=[]
 def capture(*args,**kwargs):
  rows=args[0] if args else kwargs.get('source_rows',[]);n=len(rows);state.update(phase='candidate_graph',graph_calls=state['graph_calls']+1,current_graph_segments=n,current_graph_range=[rows[0].get('idx'),rows[-1].get('idx')] if rows else [])
  call=state['graph_calls'];t=time.perf_counter();candidates,diagnostics=original(*args,**kwargs);elapsed=time.perf_counter()-t
  graphs.append({'call':call,'segments':n,'range':state['current_graph_range'],'elapsed_seconds':elapsed,'endpoint_candidates':diagnostics.get('endpoint_candidate_count'),'legal_candidates':diagnostics.get('legal_candidate_count')})
  if n>state['largest_graph_segments']:
   edges=[{'start':int(c['segment_indices'][0]),'end':int(c['segment_indices'][-1]),'endpoint_score':int(c.get('strict_endpoint_extreme_score',0))} for cs in candidates.values() for c in cs]
   dump(a.output_dir/'root_candidate_graph.json',{'domain_indices':[int(r['idx']) for r in rows],'diagnostics':diagnostics,'edges':edges});state['largest_graph_segments']=n
  state.update(phase='builder_after_graph',completed_graph_calls=state['completed_graph_calls']+1,last_graph_seconds=elapsed);dump(a.output_dir/'graph_calls.json',graphs)
  return candidates,diagnostics
 original_outcome=production_api.build_authoritative_sidepath_outcome
 def capture_outcome(*args,**kwargs):
  outcome=original_outcome(*args,**kwargs);bundle=outcome['bundle']
  dump(a.output_dir/'delivery_quality.json',{'source':'actual authoritative full outcome','quality_gate':bundle['manifest']['quality_gate'],'anomalies':bundle.get('anomalies',[])})
  return outcome
 production_api.build_authoritative_sidepath_outcome=capture_outcome
 wp.build_candidates=capture;code=1
 try:
  with (a.output_dir/'run.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
   code=review_main(['--input',str(a.input),'--output-dir',str(a.output_dir),'--ruleset','ver9','--endpoint-policy','legacy_compatible','--mode','full','--save-full-report'])
  if (a.output_dir/'analysis_report.json').exists():
   report=json.loads((a.output_dir/'analysis_report.json').read_text(encoding='utf-8'));payload=next(e['payload'] for e in report['levels'] if e['level']=='L0');dump(a.output_dir/'l0_payload.json',payload)
  if code==0 and not a.skip_analysis:
   state['phase']='anomaly_analysis'
   from analyze_ver9_full_diagnostics import analyze
   analyze(a.output_dir,state=state)
  state.update(phase='complete' if code==0 else 'failed',exit_code=code)
 finally:
  production_api.build_authoritative_sidepath_outcome=original_outcome
  wp.build_candidates=original;done.set();thread.join(timeout=1);state.update(elapsed_seconds=round(time.perf_counter()-started,3),cpu_seconds=round(time.process_time()-cpu,3));dump(a.output_dir/'progress.json',state)
 if (a.output_dir/'summary.json').exists():
  s=json.loads((a.output_dir/'summary.json').read_text(encoding='utf-8'));print(json.dumps({k:s[k] for k in ['input_segment_count','algorithm_revision','unit_type_counts','exact_once_coverage','elapsed_seconds','contract_validation']}|{'l0_audit':{k:s['l0_audit'].get(k) for k in ['pass_count','fail_count']},'exit_code':code,'output_dir':str(a.output_dir)},ensure_ascii=False))
 else:print(json.dumps({'exit_code':code,'log':str(a.output_dir/'run.log')},ensure_ascii=False))
 return code
if __name__=='__main__':raise SystemExit(main())
