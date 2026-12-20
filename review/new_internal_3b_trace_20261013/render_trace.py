import json,hashlib,html
from pathlib import Path
from datetime import datetime,timedelta
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as md
from matplotlib import font_manager,patches,ticker
P=Path(__file__).resolve().parent
for f in ['simkai.ttf','times.ttf']:font_manager.fontManager.addfont('C:/Windows/Fonts/'+f)
plt.rcParams.update({'font.family':['Times New Roman','KaiTi'],'font.size':13,'axes.unicode_minus':False,'figure.facecolor':'white'})
R=json.loads((P/'replay_results.json').read_text(encoding='utf-8'))
V=json.loads((P/'verification.json').read_text(encoding='utf-8'))
OLD=json.loads((P.parent/'pen_intercenter_area_20261013/replay_results.json').read_text(encoding='utf-8'))
def at(t):return next(x for x in R if x['time']=='2025-01-21 '+t+':00')
def dt(s):return datetime.fromisoformat(s)
S=at('11:35');F=at('11:43');capture=S['case_live_captures'][0]
pens=next(x['bound_parent_pens'] for x in OLD if x['time']==S['time'])
eligible=[x for x in R if x['price_below_A_endpoint']]
assert len(R)==818 and all(x['contract_passed'] for x in R)
assert not any(x['new_hints'] or x['ready_observations'] for x in R)
assert all(not x['outer_area_shrink'] for x in eligible)
assert S['internal_proof']['terminal_qualified'] and not S['endpoint_fractal']['confirmed']
assert F['endpoint_fractal']['confirmed'] and F['endpoint_fractal']['evidence_time']==F['time']
assert not capture['first_return'] and [x['idx'] for x in capture['completed_returns']]==[24,26]
assert at('12:29')['age_bars']==48 and at('12:30')['age_bars']==49
probe=json.loads((P/'probe1135_events.json').read_text(encoding='utf-8'))
events=json.loads((P/'events_1135.json').read_text(encoding='utf-8'))
probe_live={k:v for k,v in probe['live_nesting_observations'].items() if k!='native_source_revision'}
replay_live={k:v for k,v in events['live_nesting_observations'].items() if k!='native_source_revision'}
assert probe_live==replay_live
blue='#245A86';red='#B13F3D';green='#3A795C';grey='#607581';light='#E8EFF4'
def title(fig,a,b):
    fig.text(.05,.956,a,fontsize=25,color=blue)
    fig.text(.05,.923,b,fontsize=13,color=grey)
def style(ax):
    ax.spines[['top','right']].set_visible(False);ax.grid(axis='y',color='#E4EBEF')
    ax.xaxis.set_major_formatter(md.DateFormatter('%H:%M'))
    ax.yaxis.set_major_formatter(ticker.FormatStrFormatter('%.5f'))
    ax.set_ylabel('EURUSD 价格')
fig=plt.figure(figsize=(17,13),dpi=150)
title(fig,'11:35：笔内部预警成立，3B当下提示被外层面积门截断',
      '2025-01-21 · 时间均沿用源行情时钟｜实线只画11:35已知数据；11:40最终低点不回填')
ax=fig.add_axes([.075,.69,.87,.19]);style(ax)
for leg,n,col in [(capture['a'],'A',blue),(capture['b'],'B',grey),(capture['c'],'C',red)]:
    ax.plot([dt(leg['t1']),dt(leg['t2'])],[leg['p1'],leg['p2']],lw=3,color=col)
    mid=dt(leg['t1'])+(dt(leg['t2'])-dt(leg['t1']))/2
    ax.text(mid,(leg['p1']+leg['p2'])/2+.0004,f'{n} · L0 root {leg["idx"]}',color=col,ha='center')
ax.axhline(1.03164,color=green,ls='--',lw=1.3)
ax.text(dt('2025-01-21 05:20:00'),1.03184,'L1参照中枢 ZG=1.03164；ZD=1.02927（低于本图）',color=green)
ax.scatter(dt(S['time']),S['latest_close'],color=red,zorder=5)
ax.annotate('11:35 内部预警\n当时收盘 1.03496\n无3B提示',xy=(dt(S['time']),S['latest_close']),xytext=(dt('2025-01-21 09:35:00'),1.0395),arrowprops={'arrowstyle':'->','color':red},color=red)
ax.set_ylim(1.0312,1.0442);ax.set_xlim(dt('2025-01-21 01:55:00'),dt('2025-01-21 12:10:00'))
ax=fig.add_axes([.075,.405,.87,.225]);style(ax)
for c in S['internal_proof']['centers']:
    members=[x for x in pens if x['idx'] in c['member_stroke_indices']]
    a,b=md.date2num(dt(members[0]['t1'])),md.date2num(dt(members[-1]['t2']))
    ax.add_patch(patches.Rectangle((a,c['zd']),b-a,c['zg']-c['zd'],facecolor=light,edgecolor=grey,lw=1.5))
    ax.text((a+b)/2,c['zg']+.00023,f'Z{c["center_id"]}: {c["zd"]:.5f}–{c["zg"]:.5f}',ha='center',fontsize=11,color=grey)
for pen in pens:
    i=pen['idx']-1108;col=blue if 7<=i<=9 else '#BE752D' if 13<=i<=15 else green if i==19 else grey
    ax.plot([dt(pen['t1']),dt(pen['t2'])],[pen['p1'],pen['p2']],lw=2,color=col)
    ax.text(dt(pen['t2']),pen['p2']+(.00012 if i%2==0 else -.00022),f'P{i}',fontsize=10,ha='center',color=col)
ax.text(.01,.04,'父段C仅含当时P1–P19；P19末端是11:34 / 1.03493，仍可变化。',transform=ax.transAxes,fontsize=12)
ax.set_ylim(1.0343,1.0405);ax.set_xlim(dt('2025-01-21 05:05:00'),dt('2025-01-21 11:45:00'))
for box,values,labels,heading,col in [([.075,.155,.39,.16],[S['outer_area_a'],S['outer_area_c']],['外层 A · 46根','外层 C · 379根'],'必需外层条件：C/A = 2.10，面积没有收缩',red),([.555,.155,.39,.16],[.00328572,.000184],['枢间 D2 · P13–P15','当前末端 P19 · 未完成'],'内部条件：P19/D2 = 0.056，面积下降94.4%',green)]:
    ax=fig.add_axes(box);ax.barh(labels,values,color=[grey,col],height=.48)
    ax.set_title(heading,fontsize=14,color=col,pad=12);ax.spines[['top','right','left']].set_visible(False)
    ax.set_xlim(0,max(values)*1.3)
    for i,a in enumerate(values):ax.text(a+max(values)*.025,i,f'{a:.8f}',va='center',fontsize=13)
    ax.set_xlabel('同向负MACD柱面积 Σ|hist|；区间 (t1,t2]，不按时长归一化',fontsize=11)
fig.text(.05,.055,'历史枢间 D1=0.00459905 > D2=0.00328572；历史背驰与当前末端预警分开。',fontsize=14,color=grey)
fig.text(.05,.023,'最早可提示的3B时间 / 价格：本轮回放不存在。11:35 / 1.03496只是内部预警的参考收盘价。',fontsize=17,color=red)
fig.savefig(P/'01_1135_internal_vs_outer.png');plt.close(fig)

fig=plt.figure(figsize=(18,14),dpi=150)
title(fig,'剩余阻断条件：实际拦截与后续独立核验分列',
      '11:35官方3B循环在外层MACD面积处 continue；后续条件并未由该循环消费，下面使用同分钟来源独立核验')
rows=[
['参照中枢 / A-B-C','已知核心 L1 #20–22；ZD 1.02927 / ZG 1.03164\nA/B确认，down-up-down，根188/189/190连续','通过','通过'],
['回抽价格 / C创新低','返回最低 1.03493 > ZG 1.03164\nC 1.03493 < A终点 1.03520','通过','通过'],
['外层MACD面积\n实际首个拦截','A=0.01269939；11:35 C=0.02671568\n11:43 C=0.02722878；C/A分别2.10 / 2.14','失败：continue','仍失败'],
['首回抽 first_return\n此前算出，ready未到达','现代码计入核心后、C前的已完成反向L1 #24/#26\n两条都早于本次01/21 02:11的高点离开','false','false'],
['笔内部当前末端\n独立核验','P19 / D2 面积：0.00018400 / 0.00328572\n11:43：0.00069709 / 0.00328572；无DD/GG升级门','成立','成立'],
['当前端点底分型\n独立核验','11:35端点11:34 / 1.03493无底分型\n最终11:40 / 1.03413的底分型证据在11:43可见','缺失','具备'],
['未完成父段 / 时效\n独立核验','11:35 / 11:43原生C未完成，age=0 / 2\n12:29 age48；12:30 age49超限；12:31原生C已确认','通过','通过；稍后失效'],
['正式 / prospective尾部\n另一条入口','11:35 pending原始索引184–190，formal L0仅至187\n原始188–190无formal对应，尾部投影返回None','setup=0','setup=0'],
['1B内部观察\n独立入口，非3B门','同一C仅为WATCH：缺外层完整角色证明\n且缺外层两个分离中枢；11:35还缺端点底分型','WATCH','WATCH'],
['实际输出 / 最早时价','818个闭合前缀，ready=0、当前3B提示=0\n最早提示时间=null；提示价格=null','无提示','无提示'],
]
ax=fig.add_axes([.04,.385,.92,.485]);ax.axis('off')
table=ax.table(cellText=rows,colLabels=['检查项','当时证据 / 口径','11:35','11:43'],colWidths=[.19,.55,.12,.14],cellLoc='left',bbox=[0,0,1,1])
table.auto_set_font_size(False);table.set_fontsize(13)
for (row,col),cell in table.get_celld().items():
    cell.set_edgecolor('#D7E2EA');cell.set_facecolor('#EAF1F6' if row==0 else '#FFF1EF' if row==3 else '#FAFCFD')
    if row==3:cell.get_text().set_color(red)
fig.text(.05,.352,'首回抽口径疑点：不能把旧L1 #24/#26说成本次高点离开后已回抽两次；本轮只记录代码结果，不改规则。',fontsize=14,color=red)
fig.text(.05,.326,'旧L1 #24：01/16 19:27–01/17 16:25，roots158–166；#26：01/20 08:56–11:38，roots176–178。',fontsize=13,color=grey)
ax=fig.add_axes([.075,.12,.87,.15]);style(ax)
raw=json.loads((P/'closed_input.json').read_text(encoding='utf-8'))
part=[x for x in raw if '2025-01-21 11:20:00'<=x['time']<='2025-01-21 12:32:00']
ax.plot([dt(x['time'])+timedelta(minutes=1) for x in part],[x['close'] for x in part],color=grey,lw=1.3)
for t,txt,yoff,col in [('11:35','内部预警\n收盘1.03496\n无3B',.00135,green),('11:38','临时端点底分型\n收盘1.03511\n仍无3B',.0018,grey),('11:43','最终低点分型可见\n收盘1.03469\n仍无3B',.00125,red),('12:30','age49超过48\n收盘1.03540\n时效失效',-.00065,red)]:
    s=at(t);ax.scatter(dt(s['time']),s['latest_close'],color=col,zorder=4)
    ax.annotate(txt,xy=(dt(s['time']),s['latest_close']),xytext=(dt(s['time']),s['latest_close']+yoff),ha='center',fontsize=11,color=col,arrowprops={'arrowstyle':'->','color':col})
ax.scatter(dt('2025-01-21 11:40:00'),1.03413,marker='x',color=red,zorder=5)
ax.text(dt('2025-01-21 11:50:00'),1.03407,'11:40 / 1.03413 = 后来看到的低点，不能当作11:35提示价',fontsize=11,color=red)
ax.set_ylim(1.0337,1.0376);ax.set_xlim(dt('2025-01-21 11:20:00'),dt('2025-01-21 12:35:00'))
fig.text(.05,.072,'818 / 818契约通过；10:04–23:41闭合分钟回放，781个C创新低前缀的外层面积门全部失败。',fontsize=14,color=blue)
fig.text(.05,.044,'验收边界：保存行情上的官方无状态前缀隔离回放；没有历史生产冻结检查点，不能冒充实盘运行记录。',fontsize=13,color=grey)
fig.text(.05,.016,'只读追踪：源码 / 正式L0–L4规则 / 运行配置未变；未连接broker，未写真实MT5，未打开推送。',fontsize=13,color=grey)
fig.savefig(P/'02_gates_and_causal_clock.png');plt.close(fig)

V['traced_case_MACD_gate_reached_prefix_count']=V.pop('case_MACD_gate_reached_prefix_count',V.get('traced_case_MACD_gate_reached_prefix_count'))
V.update(price_new_low_prefix_count=len(eligible),price_new_low_outer_area_pass_count=0,
         full_probe_equals_1135_replay_live_semantics_excluding_source_revision=True,first_final_endpoint_fractal_time=F['time'],
         first_final_endpoint_fractal_reference_close=F['latest_close'],
         historical_case_event_count=sum(len(x['formal_historical_case_events']) for x in R),
         minimum_eligible_C_A_ratio=min(x['outer_area_c']/x['outer_area_a'] for x in eligible),
         first_return_semantics_note='Code counts completed opposite L1 after reference core and before C, including #24/#26 before the current high departure; episode interpretation not proven.',
         first_hint_time=None,first_hint_price=None)
for fn in ['01_1135_internal_vs_outer.png','02_gates_and_causal_clock.png']:
    V.setdefault('figures',{})[fn]='sha256:'+hashlib.sha256((P/fn).read_bytes()).hexdigest()
(P/'verification.json').write_text(json.dumps(V,ensure_ascii=False,indent=2),encoding='utf-8')
content='''<!doctype html><html lang="zh"><meta charset="utf-8"><title>3B 当下提示只读追踪</title><style>body{font-family:"Times New Roman",KaiTi;max-width:1500px;margin:30px auto;color:#24384b}img{width:100%}p{font-size:20px;line-height:1.7}a{color:#245a86}</style><h1>11:35内部预警不能产生当下3B提示</h1><p>实际首个拦截为外层A/C MACD面积：A=0.01269939，C=0.02671568，C/A=2.10。内部P19面积较D2小，只满足内部预警，不能替代必需外层门。818个闭合前缀（10:04–23:41）均通过契约，本案例当前3B提示为0，最早可提示时间和价格均不存在。</p><p>首回抽first_return=false；现代码计入参考核心之后、C之前的旧L1 #24/#26，二者都早于本次高点离开，不能据此宣称本次离开后已经返回两次。11:35无末端底分型；11:38临时端点形成底分型；最终11:40/1.03413的底分型证据在11:43可见，但其他门仍失败。12:30 age49超过48根时效。</p><img src="01_1135_internal_vs_outer.png"><img src="02_gates_and_causal_clock.png"><p>验证边界：官方无状态闭合前缀隔离回放，未拥有历史生产冻结检查点；没有把后续低点倒填成早期提示。完整原生11:35快照与裁剪回放的事件payload相同。源行情时间没有擅自转换为北京时间。源码、运行配置及正式规则未修改；未启动broker、推送或真实MT5发布。</p><p><a href="verification.json">验收摘要</a> · <a href="replay_results.json">818分钟前缀证据</a> · <a href="probe1135_gate_capture.json">11:35实际截断现场</a> · <a href="input_provenance.json">输入来源</a> · <a href="events_1135.json">11:35全部真实事件</a> · <a href="events_1143.json">11:43全部真实事件</a></p></html>'''
content=content.replace('完整原生11:35快照与裁剪回放的事件payload相同。','完整原生11:35快照与裁剪回放的实时观察语义相同，仅来源revision不同；整个事件payload并非逐字节相同。')
content=content.replace('<p>验证边界：','<p>独立1B观察入口同样未形成买点：11:35为WATCH，缺outer_complete_role_evidence_missing、outer_two_separated_centers_missing及末端底分型；11:43分型具备后两个外层条件仍缺失。这些是1B入口条件，不是3B循环的条件。</p><p>验证边界：')
(P/'report.html').write_text(content,encoding='utf-8')
print(json.dumps({'figures':list(V['figures']),'prefix_count':len(R),'earliest_hint':None,'eligible_min_area_ratio':V['minimum_eligible_C_A_ratio']},ensure_ascii=False))
