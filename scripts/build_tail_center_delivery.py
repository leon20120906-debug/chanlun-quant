"""Render accepted tail-center examples from actual V13 classifier output."""
from pathlib import Path
import sys,json,difflib,html
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'var/ver9_tail_center_delivery'
sys.path.insert(0,str(ROOT/'scripts'))
from build_rule_change_visuals import Image,ImageDraw,text,arrow,dashed,BG,INK,MUTED,BLUE,GREEN,ORANGE,RED,GRID
sys.path.insert(0,str(ROOT/'delivery/src'))
from chan_recursive_engine.pipeline.l0_whole_priority import classify_l0_whole_priority
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision

def run():
 before=json.loads((OUT/'examples_before.json').read_text(encoding='utf-8'))
 after=[dict(e,payload=classify_l0_whole_priority(e['rows'])) for e in before]
 (OUT/'examples_after.json').write_text(json.dumps(after,ensure_ascii=False,indent=2),encoding='utf-8')
 rev=sidepath_algorithm_revision()
 original=OUT/'source_before';current=ROOT/'delivery/src'
 changed=[str(p.relative_to(original)) for p in original.rglob('*.py') if p.read_bytes()!=(current/p.relative_to(original)).read_bytes()]
 assert not changed,changed
 def stable(payload):
  payload=json.loads(json.dumps(payload));payload['whole_priority_diagnostics'].pop('elapsed_ms',None);return payload
 assert [stable(e['payload']) for e in before]==[stable(e['payload']) for e in after]
 im=Image.new('RGB',(1920,1380),BG);d=ImageDraw.Draw(im)
 text(d,(50,27),'两个图例的实际程序结果：已有规则满足本次确认',42)
 text(d,(50,92),'左：本轮核对前；右：验收固化后。相同价格输入、相同坐标；生产算法未修改。',27,MUTED)
 for n,(old,new) in enumerate(zip(before,after)):
  base=160+n*535
  title='A｜识别两个中枢，保留一段上升走势' if n==0 else 'B｜识别两个中枢后，因成员 DD/GG 重叠拒绝整段'
  text(d,(50,base),title,31,GREEN if n==0 else RED)
  for col,e in enumerate([old,new]):
   left=95+col*940;right=left+790;top=base+100;bottom=base+345
   x=lambda i:left+i*(right-left)/9
   y=lambda v:bottom-(v-76)/68*(bottom-top)
   text(d,(left,base+52),('核对前 V13' if col==0 else '固化后 V13（结果相同）'),25,ORANGE if col==0 else BLUE)
   for v in [80,100,120,140]:
    d.line((left,y(v),right,y(v)),fill=GRID,width=1);text(d,(left-15,y(v)-10),str(v),19,MUTED,anchor='right')
   rows=e['rows'];points=[rows[0]['p1']]+[r['p2'] for r in rows]
   for a,b,label in [(1,4,'A'),(5,8,'B')]:
    members=rows[a:b];zd=max(r['low'] for r in members);zg=min(r['high'] for r in members);dd=min(r['low'] for r in members);gg=max(r['high'] for r in members)
    d.rectangle((x(a),y(gg),x(b),y(dd)),outline='#90afa1',width=2)
    d.rectangle((x(a),y(zg),x(b),y(zd)),fill='#d2eadd',outline=GREEN,width=2)
    text(d,((x(a)+x(b))/2,y(gg)-30),'中枢 '+label,23,GREEN,anchor='center')
   for i in range(9):d.line((x(i),y(points[i]),x(i+1),y(points[i+1])),fill='#8995a1',width=3)
   if n==1:
    for v in [107,108]:dashed(d,(x(1),y(v)),(x(8),y(v)),RED,2,5)
   for j,u in enumerate(e['payload']['final_units']):
    a,b=u['start_seg_idx'],u['end_seg_idx'];c=(ORANGE if col==0 else BLUE) if u['unit_type']=='walk' else MUTED
    arrow(d,(x(a-1),y(points[a-1])),(x(b),y(points[b])),c,5)
    dashed(d,(x(b),top),(x(b),bottom+6),c,1,6)
    label=f'{a}–{b} 走势' if u['unit_type']=='walk' else f'{a} 残段'
    text(d,((x(a-1)+x(b))/2,bottom+18+(j%2)*30),label,22,c,anchor='center')
   for i in range(1,10):text(d,((x(i-1)+x(i))/2,bottom+92),str(i),19,MUTED,anchor='center')
   text(d,(right,bottom+124),'seg 时间顺序 →',21,MUTED,anchor='right')
  note='实算：1–9 为一个走势；中枢成员为 2–4 和 6–8，真正末尾仅剩 seg 9。' if n==0 else '实算：1–5 / 6–8 为两个走势，seg 9 为残段。图例仅有 9 seg，不把残段画成已完成走势。'
  text(d,(50,base+487),note,25,GREEN if n==0 else RED)
 text(d,(50,1262),'来源：用户确认的人工价格图例，经真实 classify_l0_whole_priority 计算；并非真实行情样本。',24,MUTED)
 text(d,(50,1307),'规则与源码指纹未变：'+rev,21,MUTED)
 im.save(OUT/'actual-examples-before-after.png')
 comparison={'rule_version':after[0]['payload']['rule_version'],'algorithm_revision':rev,'production_source_changed':changed,'actual_outputs_equal_except_elapsed_ms':True,'partitions':{e['name']:[{'range':[u['start_seg_idx'],u['end_seg_idx']],'type':u['unit_type']} for u in e['payload']['final_units']] for e in after}}
 (OUT/'comparison.json').write_text(json.dumps(comparison,ensure_ascii=False,indent=2),encoding='utf-8')
 old=OUT/'files_before/tests/ver9/test_whole_priority.py';new=ROOT/'tests/ver9/test_whole_priority.py'
 (OUT/'test_changes.diff').write_text(''.join(difflib.unified_diff(old.read_text(encoding='utf-8').splitlines(True),new.read_text(encoding='utf-8').splitlines(True),fromfile='before/tests/ver9/test_whole_priority.py',tofile='after/tests/ver9/test_whole_priority.py')),encoding='utf-8')
 body='<h1>尾部第二中枢：已确认规则的验收固化</h1><img src="actual-examples-before-after.png"><p>现有 V13 已满足两个图例，本轮没有增加生产拒绝条件，没有升级规则版本。新增两例验收测试及本地规则说明。</p><p>现有 5727 seg 行情的 654 个 L0 走势中，末尾至少 5 seg 的有 22 处；按原始价格独立扫描，发现完整中枢隐藏在末尾的数量为 0。该结果只覆盖已扫描样本。</p><p>B 的整段已被 DD/GG 硬规则拒绝，但其 9 seg 输入最终留有 seg 9 残段。本次不虚构一个完整走势，也不声称已经消除所有残段。</p><p><a href="validation.json">验证记录</a> · <a href="tail_scan_before.json">独立尾部扫描</a> · <a href="test_changes.diff">新增验收测试</a></p><pre>'+html.escape(json.dumps(comparison,ensure_ascii=False,indent=2))+'</pre>'
 (OUT/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>尾部中枢验收</title><style>body{font-family:"Times New Roman",KaiTi,serif;background:#f6f8fb;color:#142b42;max-width:1600px;margin:30px auto;font-size:24px}img{width:100%}pre{font-family:"Times New Roman",KaiTi,serif;white-space:pre-wrap;font-size:19px}</style>'+body,encoding='utf-8')
 print(json.dumps(comparison,ensure_ascii=False))
if __name__=='__main__':run()
