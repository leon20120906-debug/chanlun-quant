"""Create current review data only from independently recomputed before/after runs."""
import argparse, json, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from assemble_role_alternatives_review import enriched,bundle_sides,load
from assemble_front_extend_review import read_xml


def add_relative(side):
    by={r['idx']:r for r in side['rows']}
    for u in side['units']:
        if u['type']!='walk' or u['n']<5:
            u['relative']=None
            continue
        ids=list(range(u['s']+2,u['e']+1,2));prices=[by[i]['p2'] for i in ids]
        extreme=max(prices) if u['p2']>u['p1'] else min(prices)
        u['relative']={'comparison_seg_indices':ids,'comparison_prices':prices,
            'extreme_price':extreme,'extreme_seg_indices':[i for i in ids if abs(by[i]['p2']-extreme)<=1e-10],
            'end_ok':abs(u['p2']-extreme)<=1e-10,'basis':'post_first_same_direction_p2'}
    return side


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--before',required=True,type=Path);p.add_argument('--after',required=True,type=Path);p.add_argument('--output',type=Path,default=ROOT/'review/relative_endpoint_data.json');a=p.parse_args()
    old=load(a.before/'full/bundle.json');new=load(a.after/'full/bundle.json')
    bn='旧规则：全幅例外，无内部终点门';nn='新规则：增加内部相对极值终点'
    before=bundle_sides(old,bn);after=bundle_sides(new,nn);cases={}
    for level in ['L0','L1','L2','L3','L4']:
        same=old['levels'][level]['segments']==new['levels'][level]['segments']
        cases[level]={'label':'正式 '+level+(' · 三张标注复核' if level=='L0' else ' · 只读审阅' if level=='L4' else ' · 独立全链重算'),
            'before':add_relative(before[level]),'after':add_relative(after[level]),'sameInput':same,
            'default':[402,426] if level=='L0' else [1,max(1,min(35,len(after[level]['rows'])))],
            'note':'同一份正式L0共5724根；横轴为本层seg边界，价格与编号不变，不按显示窗口重新切分。' if level=='L0' else
                   '本层输入逐字段相同。' if same else '本层价格、来源与切口随下层重新生成；默认按root L0来源对齐，两版本同号seg不等于同一个结构。'}
    for key,folder,name in [('before',a.before,bn),('after',a.after,nn)]:
        for foldername,casekey in [('fixed','fixedL0'),('L4_readonly','L4')]:
            q=load(folder/foldername/'payload.json');au=load(folder/foldername/'audit.json')
            cases.setdefault(casekey,{'label':'固定原始 L0 · 5727根','sameInput':True,'default':[403,427],
                'note':'未经正式入口适配的原始5727根；编号与正式L0不同，不混用统计。'})[key]=add_relative(enriched(q['segments'],q['final_units'],au,name+' · '+('固定L0' if casekey=='fixedL0' else 'L4只读')))
    cases['L4']['note']+=' L4本层仅只读分组，不输出L5。'
    summary={k:{'counts':v['level_counts'],'passed':v['contract_passed'],'errors':v['contract_error_count'],'quality':v['quality_gate']} for k,v in [('before',load(a.before/'full/summary.json')),('after',load(a.after/'full/summary.json'))]}
    tests={'new':read_xml(a.after/'new_tests.xml'),'selected_before':read_xml(a.before/'regression.xml'),'selected_after':read_xml(a.after/'regression.xml')}
    tests['new_failure_ids']=sorted(set(tests['selected_after']['failure_ids'])-set(tests['selected_before']['failure_ids']))
    tests['resolved_failure_ids']=sorted(set(tests['selected_before']['failure_ids'])-set(tests['selected_after']['failure_ids']))
    focus={k:[u for u in cases['L0'][k]['units'] if u['e']>=405 and u['s']<=426]for k in ['before','after']}
    marks=load(a.after/'marked_cases.json')['cases']
    for m in marks:
        m['actual_after']=[{'s':u['s'],'e':u['e'],'n':u['n'],'p1':u['p1'],'p2':u['p2']}for u in cases['L0']['after']['units'] if u['e']>=m['start'] and u['s']<=m['old_end']]
    ns=load(a.after/'full/summary.json');bs=load(a.before/'full/summary.json')
    obj={'schema':'v20_relative_endpoint_review_v1','symbol':'XAUUSD','cases':cases,'summary':summary,'tests':tests,'focus':focus,'marks':marks,
        'provenance':{'before_rule':bs['rule_version'],'after_rule':ns['rule_version'],'input_sha256':ns['input_sha256'],'source_sha256':ns['source_sha256'],
        'input_path':'delivery/tests/fixtures/ver9_xauusd_l0.json',
        'relative_end_definition':'五根及以上：比较候选内部第3、5、7…末根的同向seg终点p2；上涨取最大、下跌取最小；末点必须等于该极值（沿用1e-10比较）。首根终点是被豁免的绝对极值，不通过第2根p1再次纳入。',
        'not_changed':['三根准入','全幅例外的存在及原绝对端点门','角色重解释/九成员/DDGG/三类点','左侧极值起点','覆盖/最少走势数/前段延伸排序','结束确认/生成中/正式递归上限'],
        'scope':'只收紧长走势实际结束点；不对起点增加镜像时间约束，不使用未来点或任意固定回看根数；正式L0–L4同规则。',
        'second_image_note':'固定410起点时，414满足新相对极值门且是合法候选；但全局405–407成立后，后继从408起，最终408–410在绝对低点结束。414不是本次全局强制切口。'}}
    assert cases['L0']['sameInput']
    assert all(m['old_candidate_admitted'] is False and m['marked_candidate_admitted'] for m in marks)
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':')));print(a.output,a.output.stat().st_size)
if __name__=='__main__':main()
