import json
from pathlib import Path
from datetime import datetime
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib import font_manager,patches,ticker
ROOT=Path(__file__).resolve().parent
for f in ('simkai.ttf','times.ttf'):font_manager.fontManager.addfont('C:/Windows/Fonts/'+f)
plt.rcParams.update({'font.family':['Times New Roman','KaiTi'],'font.size':14,'axes.unicode_minus':False,
                     'figure.facecolor':'white','text.color':'#24384B','axes.labelcolor':'#24384B'})
R=json.loads((ROOT/'replay_results.json').read_text(encoding='utf-8'))
V=json.loads((ROOT/'verification.json').read_text(encoding='utf-8'))
RAW=json.loads((ROOT/'closed_prefix_input.json').read_text(encoding='utf-8'))
BLUE='#235B87';ORANGE='#BB612D';GREEN='#4F7B58';GREY='#798B9A';LIGHT='#E3ECF1'
def dt(x):return datetime.fromisoformat(x)
def at(t):return next(x for x in R if x['time']=='2025-01-21 '+t+':00')
def penid(i):return i-1108
def names(ids):return 'P'+str(penid(ids[0]))+('–P'+str(penid(ids[-1])) if len(ids)>1 else '')
def area(p):return p.get('macd') or {}
def style(ax,clock=False):
    ax.spines[['top','right']].set_visible(False)
    ax.spines[['left','bottom']].set_color('#A8B7C3')
    ax.grid(axis='y',color='#E5EBF0',lw=.7)
    ax.yaxis.set_major_formatter(ticker.FormatStrFormatter('%.5f'));ax.set_ylabel('价格')
    if clock:ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M'))
def tag(fig,title,subtitle):
    fig.text(.055,.955,title,fontsize=27,color=BLUE)
    fig.text(.055,.914,subtitle,fontsize=14,color=GREY)
def table_style(t,size=12.5):
    t.auto_set_font_size(False);t.set_fontsize(size)
    for (r,c),cell in t.get_celld().items():
        cell.set_edgecolor('#DCE5EC');cell.set_facecolor('#EAF1F6' if r==0 else '#FAFCFD')

F=at('11:43');p=F['proof'];pens=F['bound_parent_pens']
assert len(pens)==19 and p['classifier_calls']==0
assert p['historical_divergence'] is True and p['terminal_qualified'] is True
first_history=next(x for x in R if x['proof'].get('historical_divergence'))
assert first_history['time']=='2025-01-21 11:35:00'
assert at('10:51')['proof']['qualified'] is False and len(at('10:51')['bound_parent_pens'])==17

fig=plt.figure(figsize=(17,13),dpi=160)
tag(fig,'19笔验收：历史枢间背驰与当前末端预警分开',
    'EURUSD M1 · 2025-01-21 源行情时间｜11:43 快照｜只取当前父段成员笔；DD/GG、升级及正式分类调用均为0')
ax=fig.add_axes([.075,.54,.87,.32])
for j,c in enumerate(p['centers'],1):
    members=[x for x in pens if x['idx'] in c['member_stroke_indices']]
    a,b=mdates.date2num(dt(members[0]['t1'])),mdates.date2num(dt(members[-1]['t2']))
    ax.add_patch(patches.Rectangle((a,c['zd']),b-a,c['zg']-c['zd'],facecolor=LIGHT,edgecolor=GREY,lw=1.5,zorder=1))
    ax.text((a+b)/2,c['zg']+.00029,f'Z{j} · {names(c["member_stroke_indices"])}',ha='center',fontsize=13,color=GREY)
for pen in pens:
    i=penid(pen['idx']);a,b=dt(pen['t1']),dt(pen['t2'])
    col=BLUE if 7<=i<=9 else ORANGE if 13<=i<=15 else GREEN if i==19 else '#576A78'
    ax.plot([a,b],[pen['p1'],pen['p2']],color=col,lw=2.3,zorder=3)
    ax.annotate(f'P{i}',(a+(b-a)/2,(pen['p1']+pen['p2'])/2),xytext=(0,13 if pen['direction']=='up' else -17),
                textcoords='offset points',ha='center',fontsize=11,color=col,
                bbox={'facecolor':'white','edgecolor':'none','pad':.2,'alpha':.8})
ax.set_xlim(dt('2025-01-21 05:10:00'),dt('2025-01-21 11:52:00'));ax.set_ylim(1.03355,1.0407)
ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=[0,30]));style(ax,True)
ax.text(dt('2025-01-21 07:38:00'),1.0398,'历史 D1：P7–P9\n面积 0.00459905',ha='center',color=BLUE,fontsize=14)
ax.text(dt('2025-01-21 09:51:00'),1.0398,'历史 D2：P13–P15\n面积 0.00328572',ha='center',color=ORANGE,fontsize=14)
ax.text(dt('2025-01-21 11:21:00'),1.03835,'当前末端：P19\n面积 0.00069709',ha='center',color=GREEN,fontsize=14)
fig.text(.055,.465,'历史比较：D2 比 D1 面积小 28.56%；这项历史事实不直接触发当前位置预警。',fontsize=19,color=ORANGE)
fig.text(.055,.416,'当前比较：P19 对比最近已闭合的 D2；面积小 78.78%，单独输出末端面积减弱。',fontsize=19,color=GREEN)
ax=fig.add_axes([.055,.16,.89,.20]);ax.axis('off')
t=ax.table(cellText=[
    ['历史枢间段 D1','P7–P9','06:54–08:38','0.00459905','104'],
    ['历史枢间段 D2','P13–P15','09:33–10:07','0.00328572','34'],
    ['当前末端离开段','P19','10:50–11:40','0.00069709','50']],
    colLabels=['用途','实际成员笔','端点K线标签','下跌 MACD 面积','K线数'],cellLoc='center',colWidths=[.25,.18,.25,.22,.10],bbox=[0,0,1,1])
table_style(t,13)
fig.text(.055,.108,'Z1 固定ZD/ZG：1.03847–1.03896；Z2：1.03687–1.03742；Z3：1.03643–1.03645。',fontsize=13,color=GREY)
fig.text(.055,.07,'MACD 24/52/18；柱为2×(DIF−DEA)，方向负柱绝对值求和，区间 (t1,t2]；不按时长归一化。',fontsize=12.5,color=GREY)
fig.text(.055,.034,'内部面积预警不等于正式1B/3B或已发提示；外层买点、端点分型、时钟和年龄条件保持，推送未开启。',fontsize=12.5,color=BLUE)
fig.savefig(ROOT/'01_19_pens_historical_vs_terminal.png',dpi=160);plt.close(fig)

fig=plt.figure(figsize=(17,18),dpi=160)
tag(fig,'逐时点父段验收：不把响应笔提前放进内部中枢',
    '实线/彩色虚线：父段成员；浅灰线：当时可见但父段外的笔，仅展示，不参与计算｜未来笔不绘制')
panels=[('10:06',.735,'① 父段只有P1–P11，尚无枢间比较基准',
    ['P12–P15 仍在父段外','内部只有 Z1','当前预警：否','不能用最终19笔回填']),
    ('10:08',.525,'② P15进入父段，首次当前末端面积减弱',
    ['父段：P1–P15','P13–P15 对比 P7–P9','0.00328572 < 0.00459905','当时收盘：1.03650','当前端点：10:07 / 1.03643']),
    ('10:51',.315,'③ 父段只有P1–P17；P18不得组成内部第三中枢',
    ['P18 在父段外','离开段：P13–P17','0.00779557 > 0.00459905','末端减弱：否','10:52 的 P18 仍在父段外']),
    ('11:35',.105,'④ P19进入父段，历史背驰与末端预警分别成立',
    ['父段：P1–P19；Z3可识别','历史：D2 < D1','当前：P19 对比 D2','0.00018400 < 0.00328572','收盘1.03496；端点1.03493'])]
for clock,y,heading,notes in panels:
    r=at(clock);proof=r['proof'];chain=r['bound_parent_pens'];cnt=len(chain)
    ax=fig.add_axes([.075,y,.63,.153])
    for pen in r['available_strokes']:
        i=penid(pen['idx'])
        if cnt<i<=19:
            ax.plot([i-1,i],[pen['p1'],pen['p2']],color='#C9D1D7',lw=1.4,ls='--',zorder=1)
            ax.text(i-.5,(pen['p1']+pen['p2'])/2+.00013,f'P{i} 外',color=GREY,ha='center',fontsize=10)
    ax.axvspan(cnt,19.35,color='#F3F5F7',alpha=.6,zorder=0)
    ax.axvline(cnt,color=GREY,ls=':',lw=1)
    for j,c in enumerate(proof.get('centers') or [],1):
        a,b=c['start_pen_position']-1,c['end_pen_position']
        ax.add_patch(patches.Rectangle((a,c['zd']),b-a,c['zg']-c['zd'],facecolor=LIGHT,edgecolor=GREY,lw=1.3,zorder=1))
        ax.text((a+b)/2,c['zg']+.0002,f'Z{j}',color=GREY,ha='center',fontsize=13)
    current=set((proof.get('current_terminal_interval') or {}).get('native_stroke_indices') or [])
    for pen in chain:
        i=penid(pen['idx']);col=GREEN if pen['idx'] in current else BLUE
        ax.plot([i-1,i],[pen['p1'],pen['p2']],color=col,lw=2.1,ls='-' if pen['is_sure'] else '--',zorder=3)
        ax.text(i-.5,(pen['p1']+pen['p2'])/2+(.00012 if pen['direction']=='up' else -.00015),f'P{i}',color=col,ha='center',fontsize=11,
                    bbox={'facecolor':'white','edgecolor':'none','pad':.2,'alpha':.8})
    ax.scatter(cnt,chain[-1]['p2'],color=GREEN,s=30,zorder=4)
    ax.set_xlim(-.3,19.35);ax.set_ylim(1.03375,1.04055);ax.set_xticks(range(1,20));style(ax)
    ax.set_title(f'{clock} 收盘快照 · {heading}',loc='left',fontsize=15.5,pad=12)
    for k,txt in enumerate(notes):fig.text(.735,y+.132-k*.027,txt,fontsize=14.5 if k in (0,2) else 13.5,
                                          color=GREEN if clock in ('10:08','11:35') and k>=2 else BLUE if k==0 else GREY,va='top')
fig.text(.055,.054,'10:28：父段延长至P17，末端面积超过基准，撤回面积减弱观察；11:35按新成员重新建立末端比较。',fontsize=13.5,color=BLUE)
fig.text(.055,.027,'437个逐分钟前缀均按当时原生parent.constituent_stroke_indices取笔；不依据最终成员反推早期中枢。',fontsize=12.5,color=GREY)
fig.savefig(ROOT/'02_causal_parent_membership.png',dpi=160);plt.close(fig)

fig=plt.figure(figsize=(17,13),dpi=160)
tag(fig,'当前末端面积预警的出现、失效与重新出现',
    'EURUSD M1 · 2025-01-21 源行情时间｜内部模型实际输出，不是正式买点或实际推送｜完整回放05:16–12:32')
seq=[r for r in R if '2025-01-21 10:05:00'<=r['time']<='2025-01-21 11:43:00']
ax=fig.add_axes([.075,.59,.87,.26])
base=[(area(r['proof']).get('previous_leg_macd_area') or float('nan')) for r in seq]
current=[(area(r['proof']).get('current_leg_macd_area') or float('nan')) for r in seq]
times=[dt(r['time']) for r in seq]
ax.step(times,base,where='post',lw=2,color=BLUE,label='最近已闭合枢间段面积（基准）')
ax.step(times,current,where='post',lw=2,color=GREEN,label='当前末端离开段面积')
ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=[0,15,30,45]));ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M'))
ax.yaxis.set_major_formatter(ticker.FormatStrFormatter('%.6f'));ax.set_ylabel('MACD 面积');ax.grid(axis='y',color='#E5EBF0')
ax.spines[['top','right']].set_visible(False)
ax.legend(loc='lower left',bbox_to_anchor=(0,1.02),ncol=2,frameon=False,fontsize=12)
ax.set_xlim(dt('2025-01-21 10:05:00'),dt('2025-01-21 11:43:00'))
for clock,label,col in [('10:08','首次减弱',GREEN),('10:28','失效',ORANGE),('11:35','新一轮减弱',GREEN)]:
    t=dt('2025-01-21 '+clock+':00');ax.axvline(t,color=col,ls=':',lw=1.2)
    ax.text(t,.0083,label+'\n'+clock,color=col,ha='left' if clock=='10:08' else 'center',fontsize=12)
ax.set_ylim(0,.0098)
ax=fig.add_axes([.075,.442,.87,.088])
ax.step(times,[1 if r['proof'].get('terminal_qualified') else 0 for r in seq],where='post',lw=2,color=GREEN,label='当前末端减弱')
ax.step(times,[2.1+(1 if r['proof'].get('historical_divergence') else 0) for r in seq],where='post',lw=2,color=ORANGE,label='历史背驰')
ax.set_yticks([.5,2.6],['当前末端','历史比较']);ax.set_ylim(-.2,3.4)
ax.set_xlim(dt('2025-01-21 10:05:00'),dt('2025-01-21 11:43:00'))
ax.xaxis.set_major_locator(mdates.MinuteLocator(byminute=[0,15,30,45]));ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M'))
ax.spines[['top','right']].set_visible(False);ax.grid(axis='x',color='#EEF1F4')
fig.text(.075,.384,'10:51不再误标：没有内部第三中枢，历史枢间背驰未成立，当前末端面积也没有减弱。',fontsize=18,color=BLUE)
ax=fig.add_axes([.055,.145,.89,.19]);ax.axis('off')
events=[]
for clock,label in [('10:08','首次末端面积减弱'),('10:28','面积减弱失效'),('10:51','拒绝旧错误时点'),('11:35','新一轮末端面积减弱'),('11:43','末笔几何已确认，面积仍减弱')]:
    r=at(clock);parent=r['native_parent']
    events.append([clock,f'{r["latest_close"]:.5f}',label,parent['t2'][11:16]+' / '+f'{parent["p2"]:.5f}'])
t=ax.table(cellText=events,colLabels=['当时可观察时间','当时收盘价','内部观察状态','当前父段端点标签 / 价格'],
           cellLoc='center',colWidths=[.18,.17,.35,.30],bbox=[0,0,1,1]);table_style(t,12.5)
fig.text(.055,.098,'10:08的参考收盘价1.03650，不倒填为10:07的低点1.03643；11:35参考收盘价1.03496。',fontsize=13,color=BLUE)
fig.text(.055,.063,'历史背驰字段不会设置terminal_qualified；root qualified仅来自当前末端面积比较，观察可撤回。',fontsize=12.5,color=GREY)
fig.text(.055,.028,'正式L0–L4源码与运行配置SHA保持不变；未运行broker同步、未写真实MT5、未开启推送。',fontsize=12.5,color=GREY)
fig.savefig(ROOT/'03_terminal_area_warning_clock.png',dpi=160);plt.close(fig)

html='''<!doctype html><meta charset="utf-8"><title>笔内部枢间面积规则验收</title><style>body{max-width:1350px;margin:32px auto;padding:0 24px;font-family:"Times New Roman","KaiTi";color:#24384b}h1{font-size:32px}p{font-size:20px;line-height:1.65}img{width:100%;margin:24px 0;border:1px solid #dce5ec}a{color:#235b87}</style><h1>笔内部分析修改验收</h1><p>仅使用当前原生父段成员；不调用DD/GG、升级及正式分类门。历史枢间面积背驰与当前末端面积预警分别输出。437个闭合前缀逐时点回放，正式L0–L4源码及运行配置保持。内部面积预警不等于正式买点或已经发送提示。</p><p>首轮末端面积减弱：10:08，收盘1.03650；10:28失效。第二轮：11:35，收盘1.03496。10:51/10:52的P18在父段外，不能构成内部第三中枢。</p>'''
for name in ('01_19_pens_historical_vs_terminal.png','02_causal_parent_membership.png','03_terminal_area_warning_clock.png'):html+=f'<img src="{name}">'
html+='<p><a href="verification.json">验收证据</a> · <a href="replay_results.json">437前缀实际模型输出</a> · <a href="input_provenance.json">行情来源</a></p>'
(ROOT/'report.html').write_text(html,encoding='utf-8')
print(json.dumps({'images':3,'first_historical_divergence':first_history['time'],'first_terminal_area_warning':V['first_terminal_area_warning'],'report':str(ROOT/'report.html')},ensure_ascii=False))
