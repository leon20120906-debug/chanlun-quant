import json,hashlib
from pathlib import Path
from datetime import datetime,timedelta
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as md
from matplotlib import font_manager,patches,ticker
P=Path(__file__).resolve().parent
for f in ['simkai.ttf','times.ttf']:font_manager.fontManager.addfont('C:/Windows/Fonts/'+f)
plt.rcParams.update({'font.family':['Times New Roman','KaiTi'],'font.size':14,'axes.unicode_minus':False,'figure.facecolor':'white'})
B=json.loads((P/'bundle_1135.json').read_text(encoding='utf-8'))
R=json.loads((P/'replay_results.json').read_text(encoding='utf-8'))
S=next(x for x in R if x['time']=='2025-01-21 11:35:00')
O=json.loads((P.parent/'pen_intercenter_area_20261013/replay_results.json').read_text(encoding='utf-8'))
pens=next(x['bound_parent_pens'] for x in O if x['time']==S['time'])
l1=B['watch_segments_by_level']['L1'];l0=B['watch_segments_by_level']['L0']
pending=B['analysis_report']['levels'][0]['payload']['final_boundary_pending_units'][0]
assert pending['segment_indices']==list(range(184,191)) and pending['recursive_projection_blocked']
assert next(x for x in l1 if x['idx']==27)['source_root_l0_segment_indices']==list(range(179,184))
assert [x['idx'] for x in pens]==S['parent']['constituent_stroke_indices'] and len(pens)==19
assert pens[-1]['t2']=='2025-01-21 11:34:00'
blue='#245B86';grey='#607785';red='#B13F3D';green='#367859';gold='#BC782E';light='#E9F0F4'
def dt(s):return datetime.fromisoformat(s)
def title(fig,a,b):
    fig.text(.055,.94,a,fontsize=25,color=blue)
    fig.text(.055,.88,b,fontsize=14,color=grey)
def style(ax,fmt):
    ax.spines[['top','right']].set_visible(False);ax.grid(axis='y',color='#E3EBEF')
    ax.xaxis.set_major_formatter(md.DateFormatter(fmt));ax.yaxis.set_major_formatter(ticker.FormatStrFormatter('%.5f'))
    ax.set_ylabel('EURUSD 价格')
def span(ax,t1,t2,p1,p2,col=light):
    a,b=md.date2num(dt(t1)),md.date2num(dt(t2))
    ax.add_patch(patches.Rectangle((a,p1),b-a,p2-p1,facecolor=col,edgecolor=grey,alpha=.75,lw=1.3,zorder=0))
outputs=[]
fig=plt.figure(figsize=(17,7.8),dpi=170)
title(fig,'① 外部L1：先确定参照中枢、已完成走势和当前生成中尾部',
      'EURUSD M1 · 2025-01-21 11:35闭合快照｜实线=已确认L1；虚线=生成中尾部端点连线，不是正式L1')
ax=fig.add_axes([.075,.245,.87,.56]);style(ax,'%m/%d\n%H:%M')
span(ax,'2025-01-15 10:12:00','2025-01-16 19:27:00',1.02927,1.03164)
ax.axhline(1.03164,ls=':',color=green,lw=1);ax.axhline(1.02927,ls=':',color=green,lw=1)
for seg in l1:
    if seg['idx']<19:continue
    col=gold if seg['idx'] in [24,26] else blue
    ax.plot([dt(seg['t1']),dt(seg['t2'])],[seg['p1'],seg['p2']],color=col,lw=2.8)
    mid=dt(seg['t1'])+(dt(seg['t2'])-dt(seg['t1']))/2
    ax.text(mid,(seg['p1']+seg['p2'])/2+.0005,f'L1 #{seg["idx"]}',ha='center',color=col,fontsize=13)
t1=next(x for x in l0 if x['idx']==184)['t1'];t2=S['parent']['t2']
ax.axvspan(dt(t1),dt(t2),facecolor='#FFE7E2',alpha=.65)
ax.plot([dt(t1),dt(t2)],[pending['start_price'],pending['end_price']],color=red,ls='--',lw=2.5)
ax.annotate('生成中尾部184–190\n尚未正式投影为L1\n向下展开为图②',xy=(dt(t2),pending['end_price']),xytext=(dt('2025-01-19 14:00:00'),1.0405),arrowprops={'arrowstyle':'->','color':red},color=red,fontsize=14)
ax.text(dt('2025-01-15 11:00:00'),1.0342,'L1参照中枢：核心#20–22，成员#20–23\nZD=1.02927 / ZG=1.03164',fontsize=13,color=green)
ax.set_ylim(1.023,1.0455);ax.set_xlim(dt('2025-01-14 11:00:00'),dt('2025-01-21 19:00:00'))
fig.text(.055,.16,'来源映射：L1 #27 = L0 roots179–183；当前生成中尾部 = L0 roots184–190。',fontsize=16,color=blue)
fig.text(.055,.11,'#24 / #26（橙色）是首回抽代码计入的旧L1；都早于01/21 02:11本次高点离开。',fontsize=14,color=gold)
fig.text(.055,.06,'本图使用11:35快照中的参照核心，未使用后来扩展的中枢成员或后来完成的L1。',fontsize=13,color=grey)
fn='03_hierarchy_L1.png';fig.savefig(P/fn);plt.close(fig);outputs.append(fn)

fig=plt.figure(figsize=(17,8),dpi=170)
title(fig,'② 展开为L0：从L1 #27的离开，到生成中尾部的A / B / C',
      '图①L1 #27展开为179–183；红色背景184–190是同一生成中尾部；C=190将继续展开为图③')
ax=fig.add_axes([.075,.26,.87,.55]);style(ax,'%m/%d\n%H:%M')
ax.axvspan(dt('2025-01-20 11:38:00'),dt(t1),facecolor='#E6EFF6',alpha=.65)
ax.axvspan(dt(t1),dt(t2),facecolor='#FFE7E2',alpha=.45)
center=pending['forming_center_observations'][0]
span(ax,'2025-01-20 22:46:00','2025-01-21 02:11:00',center['zd'],center['zg'])
for seg in l0:
    i=seg['idx']
    if i<179:continue
    col=blue if i==188 else gold if i==189 else red if i==190 else grey
    ax.plot([dt(seg['t1']),dt(seg['t2'])],[seg['p1'],seg['p2']],color=col,lw=3 if i>=188 else 2,ls='--' if i==190 else '-')
    midpoint=dt(seg['t1'])+(dt(seg['t2'])-dt(seg['t1']))/2
    label=f'{i}' if i<188 else f'{"ABC"[i-188]} · {i}'
    ax.text(midpoint,(seg['p1']+seg['p2'])/2+.0006,label,color=col,ha='center',fontsize=14)
ax.axhline(1.03164,color=green,ls=':',lw=1.4)
ax.text(dt('2025-01-20 16:00:00'),1.03185,'外部L1参照ZG=1.03164：当前回抽仍在它上方',color=green,fontsize=13)
ax.annotate('L0尾部观察中枢185–187\nZD=1.04110 / ZG=1.04188\n仅一处，未完成正式角色',xy=(dt('2025-01-21 00:10:00'),1.0416),xytext=(dt('2025-01-20 17:40:00'),1.0465),arrowprops={'arrowstyle':'->','color':grey},color=grey,fontsize=12)
ax.annotate('11:35可见C端点\n11:34 / 1.03493\n当时收盘1.03496',xy=(dt(t2),1.03493),xytext=(dt('2025-01-21 07:00:00'),1.0445),arrowprops={'arrowstyle':'->','color':red},color=red,fontsize=14)
ax.set_xlim(dt('2025-01-20 10:50:00'),dt('2025-01-21 12:25:00'));ax.set_ylim(1.0297,1.048)
fig.text(.055,.18,'A：02:11–02:57 / 1.04339→1.03520　 B：02:57–05:15 / 1.03520→1.03999',fontsize=15,color=blue)
fig.text(.055,.125,'C：05:15–11:34 / 1.03999→1.03493，原生父段189 / WATCH root190，未完成。',fontsize=15,color=red)
fig.text(.055,.07,'外层面积 A=0.01269939；C=0.02671568，C/A=2.10：外层收缩条件失败。继续看C内部，不能替代外层门。',fontsize=14,color=red)
fn='04_hierarchy_L0.png';fig.savefig(P/fn);plt.close(fig);outputs.append(fn)

fig=plt.figure(figsize=(17,9),dpi=170)
title(fig,'③ 继续展开C：L0 root190 → 当时父段内的19笔',
      '图②的C就是本图完整P1–P19｜11:35只使用05:15–11:34数据；P19未完成，不回填11:40最终低点')
ax=fig.add_axes([.075,.36,.87,.45]);style(ax,'%H:%M')
for c in S['internal_proof']['centers']:
    members=[x for x in pens if x['idx'] in c['member_stroke_indices']]
    span(ax,members[0]['t1'],members[-1]['t2'],c['zd'],c['zg'])
    mid=dt(members[0]['t1'])+(dt(members[-1]['t2'])-dt(members[0]['t1']))/2
    ax.text(mid,c['zg']+.00033,f'Z{c["center_id"]}\n{c["zd"]:.5f}–{c["zg"]:.5f}',ha='center',color=grey,fontsize=12)
for pen in pens:
    i=pen['idx']-1108;col=blue if 7<=i<=9 else gold if 13<=i<=15 else green if i==19 else grey
    ax.plot([dt(pen['t1']),dt(pen['t2'])],[pen['p1'],pen['p2']],color=col,lw=2.5,ls='--' if i==19 else '-')
    ax.text(dt(pen['t2']),pen['p2']+(.00012 if i%2==0 else -.00020),f'P{i}',ha='center',fontsize=12,color=col)
ax.set_xlim(dt('2025-01-21 05:02:00'),dt('2025-01-21 11:47:00'));ax.set_ylim(1.03425,1.0408)
fig.text(.075,.285,'历史枢间比较',fontsize=18,color=blue)
fig.text(.075,.235,'D1：P7–P9，06:54–08:38，MACD面积0.00459905',fontsize=15,color=blue)
fig.text(.075,.185,'D2：P13–P15，09:33–10:07，MACD面积0.00328572，下降28.56%',fontsize=15,color=gold)
fig.text(.56,.285,'当前末端比较（与历史分开）',fontsize=18,color=green)
fig.text(.56,.235,'P19：10:50–11:34，面积0.00018400',fontsize=15,color=green)
fig.text(.56,.185,'P19 / D2 = 0.056，下降94.4%，内部预警成立',fontsize=15,color=green)
fig.text(.075,.115,'11:35 / 1.03496：内部预警参考收盘价。无端点底分型；外层A/C门失败，未形成当下3B提示。',fontsize=15,color=red)
fig.text(.075,.055,'阅读顺序：L1外部参照 → L0尾部A/B/C → C内部笔；本轮只重画既有11:35证据，不改规则、不打开推送。',fontsize=13,color=grey)
fn='05_hierarchy_pens.png';fig.savefig(P/fn);plt.close(fig);outputs.append(fn)
proof={'as_of_close':'2025-01-21 11:35:00','bundle_sha256':hashlib.sha256((P/'bundle_1135.json').read_bytes()).hexdigest(),
       'confirmed_last_L1':27,'confirmed_last_L1_root_members':list(range(179,184)),
       'forming_tail_members':pending['segment_indices'],'forming_tail_formally_projected':False,
       'ABC_roots':[188,189,190],'C_native_parent':189,'C_pen_members':S['parent']['constituent_stroke_indices'],
       'C_known_endpoint':{'time':t2,'price':1.03493},'reference_close':1.03496,
       'runtime_source_modified':False,'push_enabled':False,'figures':{f:hashlib.sha256((P/f).read_bytes()).hexdigest() for f in outputs}}
(P/'hierarchy_evidence.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),encoding='utf-8')
body='<!doctype html><meta charset="utf-8"><title>L1→L0→笔</title><style>body{font-family:"Times New Roman",KaiTi;max-width:1600px;margin:25px auto}img{width:100%}p{font-size:22px}</style><h1>11:35当时的L1→L0→笔</h1><p>L1 #27由179–183组成；184–190为尚未正式投影的生成中尾部。A/B/C为188/189/190，C展开为当时父段189内的P1–P19。</p>'
body+=''.join('<img src="'+f+'">' for f in outputs)
body+='<p><a href="hierarchy_evidence.json">层级来源证据</a> · <a href="report.html">完整门条件追踪</a></p>'
(P/'hierarchy.html').write_text(body,encoding='utf-8')
print(json.dumps({'figures':outputs,'membership_assertions':'passed','as_of':S['time']},ensure_ascii=False))
