import json,hashlib
from pathlib import Path
from datetime import datetime
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as md
from matplotlib import font_manager,patches,ticker
P=Path(__file__).resolve().parent
for f in ['simkai.ttf','times.ttf']:font_manager.fontManager.addfont('C:/Windows/Fonts/'+f)
plt.rcParams.update({'font.family':['Times New Roman','KaiTi'],'font.size':14,'axes.unicode_minus':False,'figure.facecolor':'white'})
V=json.loads((P/'return_structure_verification.json').read_text(encoding='utf-8'))
# Bind the real formal rows, rather than giving a WATCH row a formal label.
for check in V['full_official_snapshot_checks']:
    b=json.loads((P/('return_bundle_'+check['time'][11:16].replace(':','')+'.json')).read_text(encoding='utf-8'))
    check['formal_L1_return']=next((s for s in b['levels']['L1']['segments'] if s['source_root_l0_segment_indices']==[188,189,190]),None)
    check['watch_L1_return']=next((s for s in b['watch_segments_by_level']['L1'] if s['source_root_l0_segment_indices']==[188,189,190]),None)
assert V['full_official_snapshot_checks'][0]['formal_L1_return'] is None and V['full_official_snapshot_checks'][1]['formal_L1_return'] is not None
BEFORE=json.loads((P/'bundle_1135.json').read_text(encoding='utf-8'))
AFTER=json.loads((P/'return_bundle_1709.json').read_text(encoding='utf-8'))
Q=json.loads((P/'return_role_probe.json').read_text(encoding='utf-8'))
R=json.loads((P/'replay_results.json').read_text(encoding='utf-8'))
S=next(x for x in R if x['time']=='2025-01-21 11:35:00')
O=json.loads((P.parent/'pen_intercenter_area_20261013/replay_results.json').read_text(encoding='utf-8'))
pens=next(x['bound_parent_pens'] for x in O if x['time']==S['time'])
role=Q['184-190']['independent_role']
assert role['valid'] and Q['184-190']['independent_role_hard_failures']==[] and not Q['184-190']['accepted']
assert Q['188-190']['accepted'] and Q['188-190']['independent_role']['centers']==[]
assert V['replacement_first_complete']['time']=='2025-01-21 17:09:00'
blue='#245C89';red='#B13F3D';gold='#BD7A2C';green='#377D5B';grey='#607783';light='#E9F0F5'
def dt(s):return datetime.fromisoformat(s)
def title(fig,a,b):
    fig.text(.05,.95,a,fontsize=25,color=blue);fig.text(.05,.91,b,fontsize=14,color=grey)
def style(ax,fmt='%H:%M'):
    ax.spines[['top','right']].set_visible(False);ax.grid(axis='y',color='#E3EAF0')
    ax.yaxis.set_major_formatter(ticker.FormatStrFormatter('%.5f'));ax.xaxis.set_major_formatter(md.DateFormatter(fmt));ax.set_ylabel('EURUSD价格')
def table(ax,rows,heads,widths,fontsize=13):
    ax.axis('off');t=ax.table(cellText=rows,colLabels=heads,colWidths=widths,cellLoc='left',bbox=[0,0,1,1]);t.auto_set_font_size(False);t.set_fontsize(fontsize)
    for (i,j),cell in t.get_celld().items():
        cell.set_facecolor(light if i==0 else '#FAFCFD');cell.set_edgecolor('#D5E1E9')
    return t
files=[]
fig=plt.figure(figsize=(17,12),dpi=160)
title(fig,'① L1：184–190不是缺中枢，而是回抽起点需要重新确定',
      '只读同规则保存前缀｜上图=11:35实际快照；下图=17:09首次完成投影快照，后来的证据不倒填')
for box,b,label in [([.075,.58,.87,.265],BEFORE,'11:35：正式L1 #27仅覆盖179–183，184–190仍为生成中'),([.075,.20,.87,.265],AFTER,'17:09：L1 #27覆盖179–187；L1 #28回抽正式覆盖188–190')]:
    ax=fig.add_axes(box);style(ax,'%m/%d')
    ax.axhspan(1.02927,1.03164,facecolor=light,alpha=.8)
    for seg in b['levels']['L1']['segments']:
        if seg['idx']<19:continue
        col=red if seg['source_root_l0_segment_indices']==[188,189,190] else blue
        ax.plot([dt(seg['t1']),dt(seg['t2'])],[seg['p1'],seg['p2']],color=col,lw=2.6)
        if seg['idx'] in [20,21,22,27,28]:
            mid=dt(seg['t1'])+(dt(seg['t2'])-dt(seg['t1']))/2
            ax.text(mid,(seg['p1']+seg['p2'])/2+.0006,f'L1 #{seg["idx"]}',fontsize=12,color=col,ha='center')
    if b is BEFORE:
        ax.plot([dt('2025-01-20 22:13:00'),dt('2025-01-21 11:34:00')],[1.04333,1.03493],color=red,lw=2.3,ls='--')
        ax.annotate('固定184–190：端点门失败\n角色完整也不能补救',xy=(dt('2025-01-21 11:34:00'),1.03493),xytext=(dt('2025-01-19 12:00:00'),1.0405),arrowprops={'arrowstyle':'->','color':red},color=red,fontsize=13)
    else:
        ax.annotate('合法回抽188–190\n端点：11:40 / 1.03413\n17:09才正式投影',xy=(dt('2025-01-21 11:40:00'),1.03413),xytext=(dt('2025-01-19 12:00:00'),1.0405),arrowprops={'arrowstyle':'->','color':red},color=red,fontsize=13)
    ax.text(dt('2025-01-15 00:00:00'),1.0339,'外部参照核心#20–22\nZD=1.02927 / ZG=1.03164',fontsize=12,color=green)
    ax.set_xlim(dt('2025-01-14 10:00:00'),dt('2025-01-21 20:00:00'));ax.set_ylim(1.023,1.045)
    ax.set_title(label,loc='left',color=blue,fontsize=16,pad=10)
fig.text(.05,.10,'最早完成投影：17:09 / 当时收盘1.03860；完成见证为反向L0 roots191–193，而非11:40低点本身。',fontsize=16,color=red)
fig.text(.05,.055,'固定184–190在1096个同源C前缀中均未通过；17:09通过的是重新确定起点的188–190，不是旧候选被解锁。',fontsize=14,color=grey)
fn='06_return_structure_L1.png';fig.savefig(P/fn);plt.close(fig);files.append(fn)

fig=plt.figure(figsize=(17,12),dpi=160)
title(fig,'② L0：角色齐全，实际被长走势端点准入拒绝',
      '11:35候选184–190：184进入；185–187中枢；188–190离开。角色解析valid=true，硬角色失败为0。')
ax=fig.add_axes([.075,.53,.87,.31]);style(ax,'%m/%d\n%H:%M')
ax.axhspan(1.04110,1.04188,facecolor='#F8EACF',alpha=.7)
segrows=[s for s in BEFORE['watch_segments_by_level']['L0'] if 184<=s['idx']<=190]
for s in segrows:
    i=s['idx'];col=blue if i==184 else gold if i<=187 else red
    ax.plot([dt(s['t1']),dt(s['t2'])],[s['p1'],s['p2']],color=col,lw=3,ls='--' if i==190 else '-')
    mid=dt(s['t1'])+(dt(s['t2'])-dt(s['t1']))/2
    ax.text(mid,(s['p1']+s['p2'])/2+.00045,f'{i} · '+('进入' if i==184 else '成员' if i<=187 else '离开'),fontsize=12,color=col,ha='center')
ax.annotate('184原起点1.04333',xy=(dt(segrows[0]['t1']),1.04333),xytext=(dt('2025-01-20 23:00:00'),1.0465),arrowprops={'arrowstyle':'->','color':blue},fontsize=13,color=blue)
ax.annotate('187新高1.04339 > 1.04333\n原起点不再是全域最高',xy=(dt('2025-01-21 02:11:00'),1.04339),xytext=(dt('2025-01-21 04:20:00'),1.047),arrowprops={'arrowstyle':'->','color':red},fontsize=13,color=red)
ax.text(dt('2025-01-21 06:00:00'),1.0422,'中枢185–187：ZD=1.04110 / ZG=1.04188\n不存在缺成员、缺进入或缺离开的角色问题',fontsize=13,color=gold)
ax.set_ylim(1.034,1.049);ax.set_xlim(dt('2025-01-20 21:55:00'),dt('2025-01-21 12:10:00'))
rows=[
['严格双端','全域最高1.04339；原起点1.04333不是最高；终点1.03493为最低','失败'],
['首段全幅','184范围[1.04110, 1.04333]，不含全域高1.04339与末端低','失败'],
['末段全幅','190范围[1.03493, 1.03999]，不含全域高1.04339','失败'],
['前三根资格延续','184–186的高仅1.04333；后来187创新高，不能以旧前三根锁住起点','失败'],
['post3单中枢末端例外','需首段全幅等前提；本候选首段不全幅，不能绕过上述门','不适用'],
]
ax=fig.add_axes([.055,.18,.89,.265]);table(ax,rows,['端点通道','11:35可验证证据','结果'],[.19,.70,.11],13)
fig.text(.055,.115,'实际首次拒绝：long_walk_endpoint_extreme_violation。独立复核角色、DD/GG、九成员及BSP硬门均无失败。',fontsize=14,color=red)
fig.text(.055,.075,'反例：184–188五条因188全幅可准入；188–190三条也可准入。数量增加并不保证更合法。',fontsize=14,color=blue)
fig.text(.055,.035,'188–190在现规则下是合法三段无中枢形态（centers=[]）；仍须来源确认和后继完成证据才能正式投影。',fontsize=13,color=grey)
fn='07_return_structure_L0_roles.png';fig.savefig(P/fn);plt.close(fig);files.append(fn)

fig=plt.figure(figsize=(17,13),dpi=160)
title(fig,'③ C内部笔与结构时钟：内部预警不会补齐上层准入或完成证据',
      '上图仍固定11:35已知P1–P19；下表分别列形态、来源、末端和正式投影时点，均为源行情时钟')
ax=fig.add_axes([.075,.56,.87,.285]);style(ax)
for c in S['internal_proof']['centers']:
    members=[s for s in pens if s['idx'] in c['member_stroke_indices']]
    a,b=md.date2num(dt(members[0]['t1'])),md.date2num(dt(members[-1]['t2']))
    ax.add_patch(patches.Rectangle((a,c['zd']),b-a,c['zg']-c['zd'],facecolor=light,edgecolor=grey))
    ax.text((a+b)/2,c['zg']+.00029,f'Z{c["center_id"]} {c["zd"]:.5f}–{c["zg"]:.5f}',fontsize=11,ha='center',color=grey)
for p in pens:
    i=p['idx']-1108;col=blue if 7<=i<=9 else gold if 13<=i<=15 else green if i==19 else grey
    ax.plot([dt(p['t1']),dt(p['t2'])],[p['p1'],p['p2']],color=col,lw=2.3,ls='--' if i==19 else '-')
    ax.text(dt(p['t2']),p['p2']+(.00014 if i%2==0 else -.00022),f'P{i}',fontsize=11,ha='center',color=col)
ax.set_ylim(1.0343,1.0407);ax.set_xlim(dt('2025-01-21 05:02:00'),dt('2025-01-21 11:47:00'))
fig.text(.075,.50,'D1(P7–P9)=0.00459905；D2(P13–P15)=0.00328572；11:35 P19=0.00018400：内部面积预警成立。',fontsize=14,color=green)
clock=[
['05:26','同源188–190三段形态首次可见、准入','来源未确认；不等于已形成可正式投影的回抽'],
['06:08','185–187三成员首次全部来源确认','原始184–190仍会因端点门失败'],
['10:41','188–190末端首次低于A终点1.03520','严格末端条件具备；C仍未确认'],
['11:35','内部预警可见；参考收盘1.03496','C端点11:34 / 1.03493，无底分型；上层门不补齐'],
['11:43','最终11:40 / 1.03413底分型可见','参考收盘1.03469；原生C仍未确认'],
['12:31–12:39','188–190来源首次全确认12:31，随后撤回','12:32撤回、12:35恢复、12:37撤回；本样本12:39起持续'],
['17:09','反向191–193全确认，188–190首次完成并投影L1','当时收盘1.03860；17:08正式L1仍无188–190'],
]
ax=fig.add_axes([.055,.165,.89,.285]);table(ax,clock,['闭合时点','新出现的证据','仍须区分的限制'],[.13,.40,.47],12.5)
fig.text(.055,.108,'固定184–190：最早通过时点不存在。合法替代188–190：形态05:26，来源首确认12:31，完成投影17:09。',fontsize=15,color=red)
fig.text(.055,.066,'17:09是结构完成时点，不是3B提示时点；原3B外层面积、首回抽和时效门仍独立存在。',fontsize=14,color=red)
fig.text(.055,.025,'只读核验1096个同源C前缀及两个完整官方快照；非历史冻结检查点实盘复现。正式规则、配置未改，推送未开。',fontsize=12.5,color=grey)
fn='08_return_structure_pens_clock.png';fig.savefig(P/fn);plt.close(fig);files.append(fn)
V['role_audit_1135']={'roles_complete':True,'enter':[184],'center':[185,186,187],'leave':[188,189,190],
 'independent_role_hard_failures':[],'actual_first_rejection':'long_walk_endpoint_extreme_violation'}
V['fixed_candidate_no_admission_scope']='Same V33 rule and saved source geometry, 1096 current-C prefixes 05:26–23:41; not all conceivable future rules or changed sources.'
V['figures']={f:'sha256:'+hashlib.sha256((P/f).read_bytes()).hexdigest() for f in files}
(P/'return_structure_verification.json').write_text(json.dumps(V,ensure_ascii=False,indent=2),encoding='utf-8')
body='<!doctype html><meta charset="utf-8"><title>184–190回抽结构核验</title><style>body{font-family:"Times New Roman",KaiTi;max-width:1600px;margin:25px auto}img{width:100%}p{font-size:20px;line-height:1.6}</style><h1>184–190角色齐全，端点准入失败</h1><p>此前“缺角色”的判断已纠正：184进入、185–187中枢、188–190离开，角色硬门通过。固定184起点1.04333被187新高1.04339突破；190又不全幅，长候选准入失败。同规则同源1096前缀均未准入。三个188–190在现规则下反而是合法的无中枢形态。</p>'
body+=''.join('<img src="'+f+'">' for f in files)
body+='<p>12:31只是来源首次全确认，随后存在撤回；17:09反向191–193的来源全确认才完成188–190，并正式投影为L1。17:08/17:09两个完整官方快照契约通过，真正formal字段取levels.L1.segments，不混用WATCH局部编号。17:09收盘1.03860是结构完成时参考价，不是买点提示。</p><p>保存源行情隔离只读核验；没有历史生产冻结检查点，不称实盘复现。无规则、配置或推送修改。中文楷体，英文Times New Roman。</p><p><a href="return_structure_verification.json">结构验收摘要</a> · <a href="return_structure_clock.json">1096时点结构证据</a> · <a href="return_role_probe.json">完整角色及准入证据</a> · <a href="return_bundle_1708.json">17:08官方快照</a> · <a href="return_bundle_1709.json">17:09官方快照</a></p>'
(P/'return_structure.html').write_text(body,encoding='utf-8')
print(json.dumps({'figures':files,'fixed_184_190_first_admitted':None,'replacement_completion':'17:09 / 1.03860'},ensure_ascii=False))
