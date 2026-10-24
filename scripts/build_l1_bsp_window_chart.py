"""Show isolated window before/after and the accepted three-part expectation."""
from pathlib import Path
import json,sys
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'var/ver9_l1_bsp_guard_delivery';sys.path.insert(0,str(ROOT/'scripts'))
from build_rule_change_visuals import Image,ImageDraw,text,arrow,dashed,BG,GREEN,BLUE,ORANGE,MUTED,GRID
read=lambda p:json.loads(p.read_text(encoding='utf-8'))
b=read(OUT/'window_before/window.json');rows=b['input_rows'];actual='--actual' in sys.argv
if actual:
 a=read(OUT/'window_after/window.json');assert [(r['p1'],r['p2'],r['low'],r['high']) for r in rows]==[(r['p1'],r['p2'],r['low'],r['high']) for r in a['input_rows']]
 units=a['result']['payload']['final_units'];title='V16 实际输出：完成状态与分区';rev=a['algorithm_revision']
else:
 units=[{'start_seg_idx':1,'end_seg_idx':3,'unit_type':'walk'},{'start_seg_idx':4,'end_seg_idx':6,'unit_type':'walk'},{'start_seg_idx':7,'end_seg_idx':7,'unit_type':'boundary_pending'}];title='用户确认的预期：两段走势 + 最后一段未完成';rev='预期切法，尚非修改后程序输出'
im=Image.new('RGB',(1900,1230),BG);d=ImageDraw.Draw(im)
text(d,(55,25),'仅提供 46–52 这 7 根 seg｜末段未完成，不能吞成整段',38)
text(d,(55,85),'独立截断窗口实际执行：输入编号在计算时映射为 1–7，图上仍显示 46–52。',25,MUTED)
for n,(us,label,col) in enumerate([(b['result']['payload']['final_units'],'V15 实际输出：整个窗口被列为待确认',ORANGE),(units,title,BLUE)]):
 top=208+n*438;bottom=top+245;x=lambda i:175+i/7*1490;y=lambda v:bottom-(v-2868)/(2950-2868)*245
 text(d,(55,top-59),label,29,col)
 for v in [2870,2890,2910,2930,2950]:
  d.line((175,y(v),1665,y(v)),fill=GRID,width=1);text(d,(153,y(v)-10),f'{v:.2f}',21,MUTED,anchor='right')
 for i,r in enumerate(rows,1):
  d.line((x(i-.5),y(r['low']),x(i-.5),y(r['high'])),fill='#b8c2ca',width=2)
  d.line((x(i-1),y(r['p1']),x(i),y(r['p2'])),fill='#8a97a2',width=3)
  text(d,(x(i-.5),bottom+22),str(i+45),23,MUTED,anchor='center')
 for u in us:
  st,en=u['start_seg_idx'],u['end_seg_idx'];pending=u['unit_type']!='walk';color=ORANGE if pending else col
  p1=(x(st-1),y(rows[st-1]['p1']));p2=(x(en),y(rows[en-1]['p2']))
  if pending:dashed(d,p1,p2,color,6,11)
  else:arrow(d,p1,p2,color,6)
  dashed(d,(x(en),top),(x(en),bottom),color,1,7)
  text(d,((x(st-1)+x(en))/2,bottom+67),f'{st+45}–{en+45}'+(' 未完成' if pending else ' 走势'),25,color,anchor='center')
text(d,(55,1080),'这是独立截断窗口；完整历史里 52 后还有数据，切口和完成状态需重新计算。',25,MUTED)
text(d,(55,1120),'来源：V15 XAUUSD / 1M 正式 L1 输入 46–52；同一价格、同一坐标。实线＝走势，虚线＝未完成。',23,MUTED)
text(d,(55,1160),'前：'+b['algorithm_revision'],18,MUTED);text(d,(55,1193),'后：'+rev,18,MUTED)
name='actual-window-46-52.png' if actual else 'accepted-window-46-52.png';im.save(OUT/name)
if actual and (OUT/'report.html').exists():
 p=OUT/'report.html';s=p.read_text(encoding='utf-8').replace('<h1>','<img src="actual-window-46-52.png"><h1>',1);p.write_text(s,encoding='utf-8')
