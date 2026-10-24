"""Render verified performance parity and full-snapshot structure findings."""
from pathlib import Path
import json,sys
from PIL import Image,ImageDraw
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'delivery/src'))
from build_rule_change_visuals import BG,INK,MUTED,BLUE,GREEN,ORANGE,RED,GRID,text,paragraph,arrow
from build_third_bsp_change_visuals import draw_panel
from chan_recursive_engine.pipeline.l0_movement_classifier import _detect_complete_walk_internal_centers_v2
OUT=ROOT/'var/ver9_performance_evidence'
load=lambda p:json.loads(p.read_text(encoding='utf-8'))
full=load(ROOT/'var/ver9_performance_full/full_findings.json')
full_summary=load(ROOT/'var/ver9_performance_full/summary.json')
small=load(ROOT/'var/ver9_performance_1000/summary.json')
payload=load(ROOT/'var/ver9_performance_full/l0_payload.json');rows=payload['segments']
version=full['rule_version']
# Actual frozen baseline vs optimized output: same window, context and axes.
before=load(OUT/'before_100_200.json')['cases'][0];after=load(OUT/'after_100_200.json')['cases'][0]
assert before['graph_sha256']==after['graph_sha256'] and before['selected_roles_sha256']==after['selected_roles_sha256']
begin,end=5318,5344
visible=[r for r in rows if begin<=r['idx']<=end];lo=min(r['low'] for r in visible);hi=max(r['high'] for r in visible);pad=(hi-lo)*.1
im=Image.new('RGB',(1900,1230),BG);d=ImageDraw.Draw(im)
text(d,(65,25),'实际前后对照｜提速不改变分区和中枢成员',42)
text(d,(65,92),'同一 5300–5399 候选域、完整 5727 段三类点上下文；下图截取同一 5318–5344 区间。',25,MUTED)
for base,c,label,col in [(150,before,'优化前：冻结源码的实际结果',BLUE),(620,after,'优化后：实际结果完全一致',GREEN)]:
 units=[dict(start_seg_idx=5300+a,end_seg_idx=5300+b-1,unit_type='walk') for a,b,ok in c['path_edges'] if ok]
 roles=[dict(local_range=[5300+x['edge'][0],5300+x['edge'][1]-1],role_payload=x['role']) for x in c['selected_roles']]
 draw_panel(d,base=base,rows=rows,units=units,roles=roles,begin=begin,end=end,lo=lo-pad,hi=hi+pad,title=label,color=col,events=[])
text(d,(65,1110),'灰色：原始 seg；彩色：正式走势及边界；绿色矩形：固定 ZD/ZG，横向跨度为实际成员。',24,MUTED)
text(d,(65,1156),'规则：'+version+'；数据：ver9_xauusd_l0.json（SHA 30e7e479…）。',22,MUTED)
im.save(OUT/'actual-performance-before-after.png')
# Summary, with nonexclusive rejection counts.
im=Image.new('RGB',(1900,1160),BG);d=ImageDraw.Draw(im)
text(d,(65,28),'全量排查完成｜短走势仍有，未发现程序漏合并',43)
text(d,(65,105),'完整离线流程实际结果；这次只做等价提速，未放松九成员、DD/GG 或三类点规则。',27,MUTED)
headers=['输入规模','正式走势','完整流程耗时','L0 审计失败','内部残段']
xs=[90,450,800,1190,1540]
for x,h in zip(xs,headers):text(d,(x,190),h,28,BLUE)
for y,s in [(260,small),(335,full_summary)]:
 for x,v in zip(xs,[str(s['input_segment_count']),str(s['unit_type_counts']['walk']),str(s['elapsed_seconds'])+' 秒','0','0']):text(d,(x,y),v,34)
d.line((65,408,1835,408),fill=GRID,width=2)
text(d,(65,455),'5727 段实际诊断',34,GREEN)
paragraph(d,(65,518),'606 段正式走势中：96 段长度为 3，85 段长度为 5，合计 181 段（29.9%）。\n630 个实际中枢：263 个三成员、170 个五成员、197 个七成员。\n已选结构中：九成员漏拆、DD/GG 冲突、成员提前截断，均未发现。',1740,29)
text(d,(65,705),'604 组相邻三走势：逐组关闭提前拒绝，重新解析合并候选',31,BLUE)
paragraph(d,(65,770),'490 组有 DD/GG 冲突；302 组有九成员保护；102 组净方向不符；10 组触发反向三类点。\n原因可以同时出现，不能相加。全部 21,913 个已入图候选中，也没有漏用的跨走势合并边。',1740,28)
paragraph(d,(65,915),'边界：seg 1 为历史前缀，5726–5727 为观察尾部；它们均保留且只覆盖一次。\nL1 端点质量偏差：1000 段中 1 处、全量中 5 处；各汇总为 1 类警告。全量审计不等于所有输入的数学证明。',1740,25,MUTED)
text(d,(65,1082),'规则：'+version+'；1000 与 5727 的完整证据分别保存在对应 performance 目录。',23,MUTED)
im.save(OUT/'full-diagnostic-summary.png')
# Same-input actual accepted partition vs actual rejected candidate parsing.
reps=load(ROOT/'var/ver9_performance_full/representative_candidate_roles.json')
notes={473:'固定中枢区间分开，但成员 DD/GG 交叠：2923.93–2935.55 与 2930.01–2946.79。现有硬规则要求拆分。',2082:'返回的中枢成员不超过七，但非中枢结构内保留完整九成员见证。不能仅看最后显示的中心数量来判定可合并。',2268:'返回链的两个中心各五成员、DD/GG 不重叠；核心起于 2279 的另一套解释仍有冲突，被跨解释保护保留。补查下游仍触发反向三类点，不能仅解除跨解释保护就认定可合并。'}
for rep in reps[:3]:
 a,b=rep['range'];vis=[r for r in rows if a<=r['idx']<=b];lo=min(r['low'] for r in vis);hi=max(r['high'] for r in vis);pad=(hi-lo)*.12
 units=[u for u in payload['final_units'] if u['start_seg_idx']>=a and u['end_seg_idx']<=b]
 roles=[dict(local_range=[u['start_seg_idx'],u['end_seg_idx']],role_payload=_detect_complete_walk_internal_centers_v2([r for r in rows if u['start_seg_idx']<=r['idx']<=u['end_seg_idx']],policy='ver9')) for u in units]
 im=Image.new('RGB',(1900,1330),BG);d=ImageDraw.Draw(im)
 text(d,(65,28),f'真实案例 {a}–{b}｜为什么当前还要切开',42)
 text(d,(65,96),'上下使用相同输入和坐标；下图是被拒候选的实际解析，不是正式输出或预期修改结果。',26,MUTED)
 draw_panel(d,base=160,rows=rows,units=units,roles=roles,begin=a,end=b,lo=lo-pad,hi=hi+pad,title=f'正式结果：{len(units)} 段走势',color=GREEN,events=[])
 draw_panel(d,base=635,rows=rows,units=[dict(start_seg_idx=a,end_seg_idx=b,unit_type='walk')],roles=[dict(local_range=[a,b],role_payload=rep['role'])],begin=a,end=b,lo=lo-pad,hi=hi+pad,title='合并候选：被现有硬保护拒绝',color=RED,events=[])
 # Show the rejected proof in the same price coordinates, not only its label.
 from build_rule_change_visuals import dashed
 xx=lambda value:135+(value-a+1)/(b-a+1)*1680
 yy=lambda value:1005-(value-(lo-pad))/(hi-lo+2*pad)*315
 if a==473:
  for c in rep['role']['centers']:
   m=c['member_relative_offsets'];x0=xx(a+min(m)-1);x1=xx(a+max(m));y0=yy(c['gg']);y1=yy(c['dd'])
   for q,r in [((x0,y0),(x1,y0)),((x1,y0),(x1,y1)),((x1,y1),(x0,y1)),((x0,y1),(x0,y0))]:dashed(d,q,r,ORANGE,2)
   text(d,((x0+x1)/2,y0-24),str(c['member_count'])+' 成员 DD/GG',21,ORANGE,'center')
 if a==2082:
  offsets=rep['role']['non_center_nine_member_witnesses'][0]['member_relative_offsets'];core=vis[min(offsets):min(offsets)+3];zd=max(r['low'] for r in core);zg=min(r['high'] for r in core)
  x0=xx(a+min(offsets)-1);x1=xx(a+max(offsets));d.rectangle((x0,yy(zg),x1,yy(zd)),outline=ORANGE,width=3);text(d,((x0+x1)/2,yy(zg)-32),'2083–2091：完整九成员',23,ORANGE,'center')
 paragraph(d,(65,1120),notes[a],1750,27,INK)
 text(d,(65,1235),'规则：'+version+'；数据：ver9_xauusd_l0.json；来源：本次 5727 段 full。',22,MUTED)
 im.save(OUT/f'actual-rejected-merge-{a}-{b}.png')
# Stable node IDs: changed execution, unchanged semantics.
im=Image.new('RGB',(1900,1430),BG);d=ImageDraw.Draw(im)
text(d,(65,28),'完整框架｜本次优化计算成本，规则优先级不变',41)
text(d,(65,100),'蓝色：本次代码优化；灰色：沿用；绿色：已完成全量验证；橙色：待讨论的规则解释。',25,MUTED)
nodes=[('01','输入已确认 L0 seg','保留物理首尾；完整来源上下文'),('02','枚举完整候选范围','仍枚举所有长度，不设人为上限'),('03','必要拒绝证明','九成员预检＋保守 DD/GG 证明'),('04','完整 V2 角色解析','缓存价格、后继、成员和同簇查询'),('05','结构与三类点硬检查','保持成员、DD/GG、反向事件规则'),('06','精确后向 DP','覆盖 → 最少走势 → 极值质量'),('07','最终分区独立审计','合法切口只重算需要的起点'),('08','递归与交付','1000 / 5727 full 已完成')]
for i,(num,title,note) in enumerate(nodes):
 y=210+131*i;col=BLUE if num in ['03','04','07'] else MUTED
 d.rounded_rectangle((65,y,900,y+104),radius=8,fill='white',outline=col,width=2)
 text(d,(85,y+17),num,28,col);text(d,(153,y+15),title,29);text(d,(153,y+59),note,24,MUTED)
 if i<7:arrow(d,(480,y+108),(480,y+128),MUTED,2)
text(d,(965,180),'程序执行顺序：完整快照',31,BLUE)
paragraph(d,(965,245),'01–08 是执行依赖，不是随 seg 到来\n逐段确认的在线状态机。\n\n04a 核心资格：语义不变\n04b 连续成对成员：语义不变\n04c 同簇角色重选：语义不变\n04d 九成员 / DD/GG：语义不变',840,29)
text(d,(965,655),'seg 时间顺序：真实区间 473–485',29,GREEN)
paragraph(d,(965,715),'473–475 → 476–478 → 479–485\n实际仍为 3 段走势。\n合并会触及成员 DD/GG 冲突，\n程序没有因为“尽量少切”绕过硬规则。',840,28)
text(d,(965,958),'下一轮可讨论：L1 端点优先级',29,ORANGE)
paragraph(d,(965,1015),'全量有 5 处 L1 非极值端点偏差。\nL0 已采用结构优先、极值同分优先，\nL1+ 仍沿用旧端点标准。\n是否统一优先级，留给下一轮讨论。',840,27)
text(d,(65,1300),'已验证：18 项定向通过；100 / 200 候选图及所选角色与优化前相同；两份 full 审计零失败。',25,GREEN)
text(d,(65,1360),'规则版本保持：'+version,24,MUTED)
im.save(OUT/'framework-performance-after.png')
print('Generated 6 verified figures in '+str(OUT))
