"""Assemble review data from real before/after runs and independent new-rule probes."""
from pathlib import Path
import argparse,json,sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
from assemble_role_alternatives_review import enriched,bundle_sides,load
from assemble_relative_endpoint_review import add_relative

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--before',required=True,type=Path);p.add_argument('--after',required=True,type=Path)
    p.add_argument('--verification',type=Path,default=ROOT/'review/reverse_origin_verification.json')
    p.add_argument('--output',type=Path,default=ROOT/'review/reverse_origin_data.json');a=p.parse_args()
    old=load(a.before/'full/bundle.json');new=load(a.after/'full/bundle.json');v=load(a.verification)
    bn='旧规则：相对终点，允许末根回并';nn='新规则：反向破起点后禁止回并'
    bs=bundle_sides(old,bn);ns=bundle_sides(new,nn);cases={}
    for level in ['L0','L1','L2','L3','L4']:
        same=old['levels'][level]['segments']==new['levels'][level]['segments']
        cases[level]={'label':'正式 '+level+(' · 611–619破起点案例' if level=='L0' else ' · 只读审阅' if level=='L4' else ' · 全链重算'),
             'before':add_relative(bs[level]),'after':add_relative(ns[level]),'sameInput':same,
             'default':[601,625] if level=='L0' else [1,max(1,min(35,len(ns[level]['rows'])))],
             'note':'正式L0共5724根，两版原始行逐字段相同。611–619对应root L0的612–620；不把显示窗口作为新的输入起点。' if level=='L0' else
                     '本层输入相同。' if same else '本层价格和来源由各版下层独立生成；默认按root L0来源对齐，两边同号seg不可直接等同。'}
    for key,folder,name in [('before',a.before,bn),('after',a.after,nn)]:
        for f,casekey in [('fixed','fixedL0'),('L4_readonly','L4')]:
            q=load(folder/f/'payload.json');au=load(folder/f/'audit.json')
            cases.setdefault(casekey,{'label':'固定原始 L0 · 5727根','sameInput':True,'default':[602,626],
                'note':'未经正式适配的5727根原始L0；与正式L0编号相差一根，不混用统计。'})[key]=add_relative(enriched(q['segments'],q['final_units'],au,name+' · '+('固定L0' if casekey=='fixedL0' else 'L4只读')))
    cases['L4']['note']+=' 正式递归止于L4；L4自身分组仅只读，不生成L5。'
    for key in ['before','after']:
        for level in ['L0','L1','L2','L3','L4']:
            checks={tuple(c['range']):c['witness'] for c in v['versions'][key][level]['checks']}
            for u in cases[level][key]['units']:
                u['originCheck']={'checked':u['type']=='walk','witness':checks.get((u['s'],u['e'])),'scope':'独立按本次新门重算，不替代该版本原审计'}
    summary={k:{'counts':v['versions'][k]['summary']['level_counts'],'passed':v['versions'][k]['summary']['contract_passed'],
                'errors':v['versions'][k]['summary']['contract_error_count'],'quality':v['versions'][k]['summary']['quality_gate']}for k in ['before','after']}
    tests={'new':v['tests']['new'],'selected_before':v['tests']['before'],'selected_after':v['tests']['after'],
           'new_failure_ids':v['tests']['new_failure_ids'],'resolved_failure_ids':v['tests']['resolved_failure_ids']}
    focus={k:[u for u in cases['L0'][k]['units'] if u['e']>=604 and u['s']<=625]for k in ['before','after']}
    assert [(u['s'],u['e']) for u in focus['after']]==[(604,610),(611,615),(616,618),(619,625)]
    marks=[{'marked_end':615,'old_end':619,'label':'合法同向前段A的终点'},{'marked_end':618,'label':'合法反向B的终点：跌破A起点'}]
    obj={'schema':'v20_reverse_origin_review_v1','symbol':'XAUUSD','cases':cases,'summary':summary,'tests':tests,'focus':focus,
         'marks':marks,'breakProof':v['probes']['611-619']['witness'],'probes':v['probes'],
         'old_violations':v['versions']['before']['L0']['new_rule_violations'],
         'provenance':{'before_rule':v['versions']['before']['summary']['rule_version'],'after_rule':v['rule'],
           'input_sha256':v['versions']['after']['summary']['input_sha256'],'source_sha256':v['versions']['after']['summary']['source_sha256'],
           'definition':'同一起点的合法同向前缀A，紧接合法反向B，A/B来源均已确认、连续；B终点严格突破A起点，则禁止同起点跨过B再合并。A/B按长度由短到长通过同一政策，不要求被DP选中；末根之后的新极值不能消除证据。',
           'scope':'L0–L4统一；本次仅XAUUSD保存输入，非全部市场发布验收。仅单根反向、仅破小回撤低点、相等起点不触发。',
           'unchanged':['端点双端或首末全幅的原基础门','内部相对终点','角色重解释/九成员/DDGG/三类点','左侧极值起点','覆盖/最少走势数/前段延伸排序','结束确认和正式L4上限'],
           'necessary_sync':'尾部及独立审计同步拒绝同一起点隐藏已有A/B破坏；不设新尾部长度限制，不放宽生成中。'}}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':')));print(a.output,a.output.stat().st_size)
if __name__=='__main__':main()
