import json,subprocess,sys
from pathlib import Path
P=Path(__file__).resolve().parent;REPO=P.parents[1]
rows=json.loads((P/'closed_input.json').read_text(encoding='utf-8'))
start_time,end_time,stem=(sys.argv[1:4] if len(sys.argv)>1 else ['01:50','05:25','early_return'])
warm=next(i+1 for i,x in enumerate(rows) if x['time']=='2025-01-21 '+start_time+':00')
last=next(i+1 for i,x in enumerate(rows) if x['time']=='2025-01-21 '+end_time+':00')
inp=P/(stem+'_closed_input.json')
assert rows[last]['time']>rows[last-1]['time'] # later original row proves closure of last included bar
inp.write_text(json.dumps(rows[:last],ensure_ascii=False),encoding='utf-8')
proc=subprocess.Popen([str(REPO/'rust_core/target/release/seg_runner.exe'),'--freq','1m','--output','-',
  'json-prefix-journal','--file',str(inp),'--warmup-bars',str(warm),'--replay-bars',str(last-warm),
  '--rows-are-proven-closed'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8')
out=[]
for line in proc.stdout:
    q=json.loads(line)
    out.append({'prefix_bar_count':q['prefix_bar_count'],'closed_bar_time':q['closed_bar_time'],'l0_revision':q['l0_revision'],
                'l0_segments':q['segments']})
err=proc.stderr.read();assert proc.wait()==0,err
(P/(stem+'_prefixes.json')).write_text(json.dumps(out,ensure_ascii=False),encoding='utf-8')
assert out[0]['closed_bar_time']>rows[warm-1]['time'] and out[-1]['prefix_bar_count']==last
print(json.dumps({'prefixes':len(out),'first':out[0]['closed_bar_time'],'last':out[-1]['closed_bar_time']},ensure_ascii=False))
