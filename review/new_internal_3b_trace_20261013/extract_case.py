import hashlib,json,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parent;REPO=ROOT.parents[1]
prior=REPO/'review/pen_intercenter_area_20261013'
proof=json.loads((prior/'input_provenance.json').read_text(encoding='utf-8'))
source=Path(proof['source']);digest=hashlib.sha256(source.read_bytes()).hexdigest()
assert digest==proof['source_sha256']
full=json.loads(source.read_text(encoding='utf-8-sig'))['rows']
rows=[x for x in full if '2025-01-02 00:00:00'<=x['time']<='2025-01-21 23:40:00']
old=json.loads((prior/'closed_prefix_input.json').read_text(encoding='utf-8'))
assert rows[:len(old)]==old
assert any(x['time']>'2025-01-21 23:40:00' for x in full)
inp=ROOT/'closed_input.json';inp.write_text(json.dumps(rows,ensure_ascii=False),encoding='utf-8')
warm=next(i+1 for i,x in enumerate(rows) if x['time']=='2025-01-21 10:03:00')
exe=REPO/'rust_core/target/release/seg_runner.exe'
protected=[*list((REPO/'delivery/src/chan_recursive_engine/pipeline').glob('*.py')),
           *[REPO/x for x in ('rust_core/src/a_share_scanner/internal_prediction.py','rust_core/src/chan_bsp/online/l0_internal.py',
           'rust_core/src/chan_bsp/online/nesting_positioning.py','rust_core/src/chan_bsp/bundle.py','rust_core/src/mt5_sync_support/sidepath_observers.py',
           'rust_core/config/mt5_sync.18.json')]]
hashes={str(x):hashlib.sha256(x.read_bytes()).hexdigest() for x in protected}
(ROOT/'protected_hashes_before.json').write_text(json.dumps(hashes,ensure_ascii=False,indent=2),encoding='utf-8')
cmd=[str(exe),'--freq','1m','--output','-','json-prefix-journal','--file',str(inp),
     '--warmup-bars',str(warm),'--replay-bars',str(len(rows)-warm),'--rows-are-proven-closed']
p=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8')
out=[];keys=('idx','t1','t2','p1','p2','direction','is_sure','begin_bar_idx','end_bar_idx','constituent_stroke_indices')
for line in p.stdout:
    r=json.loads(line);s=r['terminal_source'];natives=s['segments']
    target=next((x for x in natives if x['idx']==189),None)
    parents=[*natives[-2:]]+([target] if target else [])
    ids={i for x in parents for i in x['constituent_stroke_indices']}
    endpoints={x['end_bar_idx'] for x in parents}
    fractals=[f for f in s['fractals'] if any(f['middle']['raw_begin_bar_idx']<=i<=f['middle']['raw_end_bar_idx'] for i in endpoints)]
    thin={**s,'segments':[{k:x[k] for k in keys} for x in natives],
          'strokes':[x for x in s['strokes'] if x['idx'] in ids],'fractals':fractals}
    if r['closed_bar_time']=='2025-01-21 11:35:00':
        (ROOT/'native_1135_full.json').write_text(json.dumps(r,ensure_ascii=False),encoding='utf-8')
    out.append({'prefix_bar_count':r['prefix_bar_count'],'closed_bar_time':r['closed_bar_time'],
                'l0_revision':r['l0_revision'],'l0_segments':r['segments'],'terminal_source':thin,
                'fractal_filter':'all fractals matching last_two_native_or_case_parent_endpoint; no matching candidate omitted'})
err=p.stderr.read();code=p.wait();assert code==0,(code,err)
assert len(out)==818,(len(out),warm,len(rows))
oldprefix=json.loads((prior/'native_prefixes.json').read_text(encoding='utf-8'))
oldby={x['closed_bar_time']:x for x in oldprefix}
assert all(x['l0_revision']==oldby[x['closed_bar_time']]['l0_revision'] for x in out if x['closed_bar_time'] in oldby)
(ROOT/'case_prefixes.json').write_text(json.dumps(out,ensure_ascii=False),encoding='utf-8')
(ROOT/'input_provenance.json').write_text(json.dumps({'source':str(source),'source_sha256':digest,
    'runner_sha256':hashlib.sha256(exe.read_bytes()).hexdigest(),'prefix_count':len(out),'first':out[0]['closed_bar_time'],
    'last':out[-1]['closed_bar_time'],'strict_later_original_row_closure_proof':True,'previous_native_revisions_match':True,
    'native_evidence_fields_filtered_without_dropping_case_gates':True,'source_modified':False,'rules_modified':False,'push_enabled':False},
    ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'prefixes':len(out),'first':out[0]['closed_bar_time'],'last':out[-1]['closed_bar_time'],'runner':err.strip()},ensure_ascii=False))
