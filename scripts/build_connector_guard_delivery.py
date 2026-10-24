"""Render actual same-input V10/V11 full partitions and role members."""
from pathlib import Path
import json,sys
from PIL import Image,ImageDraw
ROOT=Path(__file__).resolve().parents[1]
from build_rule_change_visuals import BG,INK,MUTED,BLUE,GREEN,ORANGE,RED,GRID,text,paragraph,arrow
from build_third_bsp_change_visuals import draw_panel
OUT=ROOT/'var/ver9_connector_center_guard'
load=lambda p:json.loads(p.read_text(encoding='utf-8'))
def full_roles(findings):
 groups={}
 for c in findings['selected_centers']:
  start,stop=c['walk_range'];groups.setdefault((start,stop),[]).append({'member_relative_offsets':[i-start for i in c['member_indices']],'core_relative_offsets':[i-start for i in c['core_indices']],'zd':c['zd'],'zg':c['zg'],'dd':c['dd'],'gg':c['gg']})
 return [dict(local_range=list(k),role_payload={'centers':v}) for k,v in groups.items()]
def tidy_dense_labels(d,base,units,begin,end):
 if end-begin+1<=70:return
 bottom=base+370;xx=lambda value:135+(value-begin+1)/(end-begin+1)*1680
 d.rectangle((85,bottom+26,1835,bottom+94),fill=BG)
 for i,u in enumerate(units):
  a,b=u['start_seg_idx'],u['end_seg_idx'];text(d,((xx(a-1)+xx(b))/2,bottom+28+20*(i%2)),f'{a}–{b}',18,MUTED,'center')
 for idx in range(begin-1,end+1,max(1,(end-begin+1)//13)):text(d,(xx(idx),bottom+75),str(idx),17,MUTED,'center')

def main():
 old_dir=ROOT/'var/ver9_entry_center_guard/full';new_dir=OUT/'full';old=load(old_dir/'l0_payload.json');new=load(new_dir/'l0_payload.json');old_s=load(old_dir/'summary.json');new_s=load(new_dir/'summary.json');before=load(OUT/'before.json');findings=load(new_dir/'full_findings.json');old_findings=load(old_dir/'full_findings.json');locals_after=load(OUT/'local_after.json')
 assert old_s['source_file_sha256']==new_s['source_file_sha256'];rows=old['segments'];old_roles=full_roles(old_findings);new_roles=full_roles(findings)
 old_cuts={u['start_seg_idx']-1 for u in old['final_units']}|{u['end_seg_idx'] for u in old['final_units']};new_cuts={u['start_seg_idx']-1 for u in new['final_units']}|{u['end_seg_idx'] for u in new['final_units']};common=old_cuts&new_cuts
 cases=[]
 for target_start,target_end in [(356,372),(270,296),(598,618)]:
  begin=max(c for c in common if c<target_start)+1;end=min(c for c in common if c>=target_end);vis=[r for r in rows if begin<=r['idx']<=end];lo=min(r['low'] for r in vis);hi=max(r['high'] for r in vis);pad=(hi-lo)*.12
  old_u=[u for u in old['final_units'] if begin<=u['start_seg_idx'] and u['end_seg_idx']<=end];new_u=[u for u in new['final_units'] if begin<=u['start_seg_idx'] and u['end_seg_idx']<=end]
  im=Image.new('RGB',(1900,1320),BG);d=ImageDraw.Draw(im);text(d,(65,28),f'实际全量前后｜{begin}–{end} 的连接中枢处理',42);text(d,(65,98),'同一 5727 段完整快照、相同横纵坐标；显示范围取两版共有边界，不混用局部求解结果。',25,MUTED)
  draw_panel(d,base=160,rows=rows,units=old_u,roles=old_roles,begin=begin,end=end,lo=lo-pad,hi=hi+pad,title=f'V10 修改前：{len(old_u)} 段走势',color=BLUE,events=[])
  tidy_dense_labels(d,160,old_u,begin,end)
  # Explicitly mark the omitted complete center in the old connector.
  for w in before['violations']:
   if w['walk_range']!=[target_start,target_end]:continue
   xx=lambda value:135+(value-begin+1)/(end-begin+1)*1680
   yy=lambda value:530-(value-(lo-pad))/(hi-lo+2*pad)*315
   x0=xx(w['members'][0]-1);x1=xx(w['members'][1]);d.rectangle((x0,yy(w['zg']),x1,yy(w['zd'])),outline=ORANGE,width=3);text(d,((x0+x1)/2,yy(w['zg'])-31),f"连接内 {w['member_count']} 成员中枢",23,ORANGE,'center')
  draw_panel(d,base=635,rows=rows,units=new_u,roles=new_roles,begin=begin,end=end,lo=lo-pad,hi=hi+pad,title=f'V11 修改后：{len(new_u)} 段走势，实际连接均无中枢',color=GREEN,events=[])
  tidy_dense_labels(d,635,new_u,begin,end)
  paragraph(d,(65,1120),'灰色折线＝原始 seg；蓝／绿＝实际分区；绿色矩形＝正式中枢；橙色＝旧连接内被略过的中枢。\n新分区由全部合法候选重新求解，不冻结原切口后机械增加短块。',1740,25)
  text(d,(65,1233),'版本：V10 entry_center_guard → V11 connector_center_guard；来源：ver9_xauusd_l0.json。',23,MUTED);im.save(OUT/f'actual-full-{target_start}-{target_end}.png');cases.append({'target':[target_start,target_end],'display_range':[begin,end],'before_ranges':[[u['start_seg_idx'],u['end_seg_idx']] for u in old_u],'after_ranges':[[u['start_seg_idx'],u['end_seg_idx']] for u in new_u]})
 # Synthetic positive control, explicitly separate from actual market figures.
 long_cases=load(OUT/'long_connector_after.json');positive=next(c for c in long_cases if c['requested_connector_length']==41);rr=positive['rows'];rrole=positive['after_role'];rmin=min(r['low'] for r in rr);rmax=max(r['high'] for r in rr);pad=(rmax-rmin)*.08
 im=Image.new('RGB',(1900,960),BG);d=ImageDraw.Draw(im);text(d,(65,28),'正向验证｜41 个 seg 的连接仍可保留',43);text(d,(65,98),'合成阶梯价格结构，用于验证长度不设上限；这是实际程序结果，不是实际行情。',26,MUTED)
 draw_panel(d,base=170,rows=rr,units=[{'start_seg_idx':1,'end_seg_idx':len(rr),'unit_type':'walk'}],roles=[{'local_range':[1,len(rr)],'role_payload':rrole}],begin=1,end=len(rr),lo=rmin-pad,hi=rmax+pad,title='整个 49 seg 范围：一个合法走势，连接为 seg 5–45',color=GREEN,events=[])
 x0=135+4/49*1680;x1=135+45/49*1680;d.line((x0,660,x1,660),fill=BLUE,width=4);d.line((x0,652,x0,670),fill=BLUE,width=3);d.line((x1,652,x1,670),fill=BLUE,width=3);text(d,((x0+x1)/2,627),'连接 seg 5–45：41 段，无中枢',26,BLUE,'center')
 paragraph(d,(65,705),'连接持续上下交替，但反向三段没有共同价格重叠，因此没有形成中枢。\n实际 5、11、21、41 seg 连接均继续合法；只检查结构，不设置连接长度门槛。',1740,29)
 text(d,(65,875),'当前规则：'+new['rule_version']+'；合成输入与实际角色见 long_connector_after.json。',23,MUTED);im.save(OUT/'actual-long-connector.png')
 # Full framework after implementation.
 im=Image.new('RGB',(1900,1410),BG);d=ImageDraw.Draw(im);text(d,(65,28),'实施后框架｜连接无中枢，seg 数量不限',43);text(d,(65,96),'蓝色＝已修改；灰色＝沿用；绿色＝实际验证；橙色＝本轮未改。节点编号保持不变。',26,MUTED)
 nodes=[('01','输入已确认 L0 seg','完整价格上下文、物理首尾'),('02','枚举全部候选','无候选或连接 seg 长度上限'),('03','角色可行性预检','同步连接无中枢资格'),('04','完整 V2 角色选择','拒绝有中枢的连接，继续找合法解释'),('05','结构与三类点检查','九成员 / DD/GG / 反向事件保持'),('06','精确 DP','覆盖 → 最少走势 → 极值质量'),('07','最终分区独立审计','连接中枢是硬失败，保留具体见证'),('08','递归与交付','完整离线结果已生成；L1+隔离')]
 for i,(num,title,note) in enumerate(nodes):
  y=195+i*126;col=BLUE if num in ['03','04','07'] else MUTED;d.rounded_rectangle((65,y,910,y+104),radius=8,fill='white',outline=col,width=2);text(d,(85,y+15),num,28,col);text(d,(155,y+14),title,29);text(d,(155,y+62),note,24,MUTED)
  if i<7:arrow(d,(480,y+108),(480,y+123),MUTED,2)
 text(d,(970,195),'程序执行：完整快照求解',30,BLUE);paragraph(d,(970,255),'04a 反向三段共同价格重叠：保留\n04b 最大成对成员：保留\n04c 同簇角色选择：连接资格已更新\n04d 起始与连接硬保护：已同步\n\n方向交替本身不是中枢。\n无中枢的连接可以继续延长。',820,28)
 text(d,(970,635),'seg 时间顺序与验证',30,GREEN);paragraph(d,(970,695),f"旧连接 360–364：\n360 进入 → 361–363 核心 → 364 离开。\n原角色不再合法，重新选择整个分区。\n\n全量正式走势：638 → {len(new['final_walks'])}。\n连接中枢：17 → {len(findings['selected_connector_center_violations'])}。\n起始中枢：0 → {len(findings['selected_entry_center_violations'])}。",820,28)
 text(d,(970,1070),'本轮未改',29,ORANGE);paragraph(d,(970,1120),'末尾结构继续保留原九成员保护。\nL1+ 端点和分段标准仍沿用原规则。',820,26)
 text(d,(65,1260),'实测来源：V10 / V11 同一 5727 段 full；连接见证另按实际价格独立扫描，不只读取解析器标签。',25,MUTED);text(d,(65,1320),'当前规则：'+new_s.get('whole_priority_diagnostics',{}).get('rule_version',new['rule_version']),24,MUTED);im.save(OUT/'framework-after.png')
 comparison={'source_sha256':new_s['source_file_sha256'],'before_version':old['rule_version'],'after_version':new['rule_version'],'before_walks':len(old['final_walks']),'after_walks':len(new['final_walks']),'before_connector_center_count':before['violating_connector_count'],'after_connector_center_count':len(findings['selected_connector_center_violations']),'actual_full_cases':cases,'limits':'One complete snapshot plus directed role/graph tests; not a proof of all possible input interpretations.'};(OUT/'full_comparison.json').write_text(json.dumps(comparison,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(comparison,ensure_ascii=False))
if __name__=='__main__':main()
