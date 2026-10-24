"""Assemble actual before/after runs. Fixed-endpoint probes are not full-run cuts."""
from pathlib import Path
import argparse,json,sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
from assemble_role_alternatives_review import enriched,bundle_sides,load
from assemble_relative_endpoint_review import add_relative

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--before',required=True,type=Path);p.add_argument('--after',required=True,type=Path);p.add_argument('--verification',type=Path,default=ROOT/'review/extreme_overlap_verification.json');p.add_argument('--output',type=Path,default=ROOT/'review/extreme_overlap_data.json');a=p.parse_args()
    old=load(a.before/'full/bundle.json');new=load(a.after/'full/bundle.json');v=load(a.verification)
    bn='旧规则：只检查中枢之间的DD/GG';nn='新规则：同时检查后序中枢与极值seg'
    bs=bundle_sides(old,bn);ns=bundle_sides(new,nn);cases={}
    for level in ['L0','L1','L2','L3','L4']:
        same=old['levels'][level]['segments']==new['levels'][level]['segments']
        cases[level]={'label':'正式 '+level+(' · 全链实际结果' if level!='L4' else ' · 本层只读审阅'),
          'before':add_relative(bs[level]),'after':add_relative(ns[level]),'sameInput':same,'default':[924,943]if level=='L0'else[1,max(1,min(30,len(ns[level]['rows'])))],
          'note':'正式L0两版5724根输入完全相同；924–936对应root925–937。粗线是全局重算结果，不强制保留局部3＋5＋5。'if level=='L0'else'本层输入相同。'if same else'本层输入由各版下层独立生成；默认按root L0来源对齐，同号seg不可直接等同。'}
    for key,folder,name in [('before',a.before,bn),('after',a.after,nn)]:
        for f,casekey in [('fixed','fixedL0'),('L4_readonly','L4')]:
            q=load(folder/f/'payload.json');au=load(folder/f/'audit.json');cases.setdefault(casekey,{'label':'固定原始 L0 · 5727根','sameInput':True,'default':[925,944],'note':'未经正式入口适配的原始5727根；本视图原始925对应正式924，不混用编号。'})[key]=add_relative(enriched(q['segments'],q['final_units'],au,name+' · '+('固定原始L0'if casekey=='fixedL0'else'L4只读')))
    cases['L4']['note']+=' 正式递归止于L4；该层分组只读，不生成L5。'
    for key in ['before','after']:
        for level in ['L0','L1','L2','L3','L4']:
            checks={tuple(c['range']):c for c in v['versions'][key][level]['checks']}
            for u in cases[level][key]['units']:
                c=checks.get((u['s'],u['e']));u['extremeCheck']={'checked':c is not None,'witnesses':c['witnesses']if c else[],'center_count':c['center_count']if c else 0}
    summary={k:{'counts':v['versions'][k]['summary']['level_counts'],'passed':v['versions'][k]['summary']['contract_passed'],'errors':v['versions'][k]['summary']['contract_error_count'],'quality':v['versions'][k]['summary']['quality_gate']}for k in ['before','after']}
    tests={'new':v['tests']['new'],'selected_before':v['tests']['before'],'selected_after':v['tests']['after'],'new_failure_ids':v['tests']['new_failure_ids'],'resolved_failure_ids':v['tests']['resolved_failure_ids']}
    focus={k:[u for u in cases['L0'][k]['units']if u['e']>=924 and u['s']<=973]for k in ['before','after']}
    local=[];rows={r['idx']:r for r in cases['L0']['after']['rows']}
    for s,e in v['probes']['fixed_924_936']['path']:local.append({'s':s,'e':e,'n':e-s+1,'p1':rows[s]['p1'],'p2':rows[e]['p2']})
    oldbad=[c for c in v['versions']['before']['L0']['checks']if c['witnesses']]
    data={'schema':'v20_initial_extreme_overlap_v1','symbol':'XAUUSD','cases':cases,'summary':summary,'tests':tests,'focus':focus,'local':local,'probes':v['probes'],'old_violations':oldbad,
      'provenance':{'before_rule':v['versions']['before']['summary']['rule_version'],'after_rule':v['rule'],'input_sha256':v['versions']['after']['summary']['input_sha256'],'source_sha256':v['versions']['after']['summary']['source_sha256'],
       'definition':'每套完整角色解释至少有两个独立中枢时：候选首seg的p1若是全候选方向起点极值，就将第二及之后各中枢成员DD/GG与首seg[p1,p2]区间作相交检查。部分、包含、接触均否决该解释；不要求首seg全幅。另一个完整合法解释仍可采用。',
       'anchor_scope':'仅当前候选第一根seg，且其p1为本候选方向极值。不是任意更早或内部大seg，也不是末根对称扩展。',
       'price_scope':'当层p1/p2；成员包络从实际成员重算；区间接触算重叠，无新增DD/GG容差。起点极值沿用1e-10。',
       'unchanged':['端点双端/首末全幅','内部相对终点','反向破起点','九成员/独立DDGG/三类点','完整合法角色搜索','左侧起点','全部原DP及前段延伸排序','确认与尾部','正式止于L4'],
       'scope':'同一保存XAUUSD。当前样本全链通过不等于全部旧测试或全部市场通过。固定3+5+5与完整历史9+5+3+33为不同范围的实际计算，不互相冒充。'}}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(data,ensure_ascii=False,separators=(',',':')));print(a.output,a.output.stat().st_size)
if __name__=='__main__':main()
