import hashlib,json,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parent
REPO=ROOT.parents[1]
import os
SOURCE=Path(os.environ['CHAN_TRACE_INPUT_DIR'])
raw=json.loads((SOURCE/'closed_prefix_input.json').read_text(encoding='utf-8'))
warmup=next(i+1 for i,r in enumerate(raw) if r['time']=='2025-01-21 05:15:00')
inp=ROOT/'closed_prefix_input.json'
inp.write_text(json.dumps(raw,ensure_ascii=False),encoding='utf-8')
exe=REPO/'rust_core/target/release/seg_runner.exe'
command=[str(exe),'--freq','1m','--output','-','json-prefix-journal','--file',str(inp),
         '--warmup-bars',str(warmup),'--replay-bars',str(len(raw)-warmup),'--rows-are-proven-closed']
p=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8')
out=[]
for line in p.stdout:
    r=json.loads(line);src=r['terminal_source']
    parent=next((x for x in src['segments'] if x['t1']=='2025-01-21 05:15:00' and x['direction']=='down'),None)
    out.append({'prefix_bar_count':r['prefix_bar_count'],'closed_bar_time':r['closed_bar_time'],
        'l0_revision':r['l0_revision'],'parent':parent,
        'strokes':[x for x in src['strokes'] if 1109<=x['idx']<=1130]})
err=p.stderr.read();code=p.wait();assert code==0,(code,err)
assert len(out)==437
old=json.loads((SOURCE/'pen_causal_prefixes.json').read_text(encoding='utf-8'))
assert all(a['prefix_bar_count']==b['prefix_bar_count'] and a['l0_revision']==b['l0_revision'] for a,b in zip(out,old))
at1051=next(x for x in out if x['closed_bar_time']=='2025-01-21 10:51:00')
assert at1051['parent']['constituent_stroke_indices']==list(range(1109,1126))
assert 1126 not in at1051['parent']['constituent_stroke_indices']
(ROOT/'native_prefixes.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
original=json.loads((SOURCE/'provenance.json').read_text(encoding='utf-8'))
source_hash=hashlib.sha256(Path(original['source']).read_bytes()).hexdigest()
assert source_hash==original['sha256']
provenance={'source':original['source'],'source_sha256':source_hash,'native_runner_sha256':hashlib.sha256(exe.read_bytes()).hexdigest(),
    'closure_proof':original['closure_proof'],'prefix_count':len(out),'old_native_revisions_exact_match':True,
    'source_modified':False,'rules_modified_during_extraction':False,'real_mt5_written':False,'push_enabled':False}
(ROOT/'input_provenance.json').write_text(json.dumps(provenance,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'prefixes':len(out),'first':out[0]['closed_bar_time'],'last':out[-1]['closed_bar_time'],
    'native_revisions_match':True,'1051_parent_pens':len(at1051['parent']['constituent_stroke_indices']),
    'source_hash_matches':True},ensure_ascii=False))
