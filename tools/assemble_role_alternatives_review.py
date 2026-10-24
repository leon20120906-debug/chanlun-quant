"""Assemble source-aligned HTML data from two actual offline runs.
No synthetic rows or manually edited boundaries are used.
"""
from __future__ import annotations
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from assemble_left_anchor_review import compact,load
from assemble_front_extend_review import read_xml

def ranges(ids):
    ids=sorted(set(ids));out=[]
    for n in ids:
        if not out or n>out[-1][-1]+1:out.append([n])
        else:out[-1].append(n)
    return '、'.join(str(g[0]) if len(g)==1 else f'{g[0]}–{g[-1]}' for g in out)

def enriched(rows,units,audit,name):
    result=compact(rows,units,audit,name)
    am={(u.get('start_seg_idx'),u.get('end_seg_idx')):u for u in audit.get('unit_audits',[])}
    for u in result['units']:
        aa=am.get((u['s'],u['e']),{});centers=[]
        for c in aa.get('centers',[]):
            ids=c.get('member_global_indices') or c.get('segment_indices') or []
            if not ids:continue
            centers.append(dict(s=min(ids),e=max(ids),members=ids,core=c.get('core_member_global_indices') or c.get('core_segment_indices') or [],
                 extension=c.get('extension_global_indices') or [],zd=c['zd'],zg=c['zg'],dd=c.get('dd'),gg=c.get('gg'),n=len(ids)))
        u['centers']=centers
        if u['type']!='walk':u['roleText']='历史前缀保留，不向上投影' if u['type']=='historical_prefix_residual' else '最右生成中，尚无完整结束结构' if u['type']=='boundary_pending' else '明确失败，不作为完成走势';u['roles']=[];continue
        roleparts=[];cursor=u['s']
        for i,c in enumerate(centers):
            if c['s']>cursor:roleparts.append({'type':'entry' if i==0 else 'connector','s':cursor,'e':c['s']-1})
            roleparts.append({'type':'center','s':c['s'],'e':c['e'],'core':c['core'],'member_count':c['n']})
            cursor=c['e']+1
        if centers and cursor<=u['e']:roleparts.append({'type':'leave','s':cursor,'e':u['e']})
        u['roles']=roleparts
        labels={'entry':'进入','center':'中枢','connector':'连接','leave':'离开'}
        u['roleText']=' ｜ '.join(labels[p['type']]+ranges(range(p['s'],p['e']+1))+(f"（核心{ranges(p['core'])}，{p['member_count']}成员）" if p['type']=='center' else '') for p in roleparts) or '三根最小走势；按原准入规则核查'
        u['third_bsp_events']=aa.get('third_bsp_events',[])
    return result

def bundle_sides(b,name):
    ctx=b['manifest']['coordinate_context']['formal']['levels'];runs={r['level']:r for r in b['manifest']['level_runs']}
    return {k:enriched(v['segments'],ctx.get(k,{}).get('final_units',[]),runs.get(k,{}).get('fallback_after',{}),name+' · '+k) for k,v in b['levels'].items()}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--before',required=True,type=Path);p.add_argument('--after',required=True,type=Path);p.add_argument('--output',type=Path,default=ROOT/'review/role_alternatives_data.json');a=p.parse_args()
    old=load(a.before/'full/bundle.json');new=load(a.after/'full/bundle.json');bn='原版：首核心簇＋跨解释保护';nn='新规则：完整合法角色解释'
    b=bundle_sides(old,bn);n=bundle_sides(new,nn);cases={}
    for level in ['L0','L1','L2','L3','L4']:
        equal=old['levels'][level]['segments']==new['levels'][level]['segments']
        cases[level]={'label':'正式 '+level+(' · 258–266案例' if level=='L0' else ' · 仅本层只读审阅' if level=='L4' else ' · 全链重算'),
              'before':b[level],'after':n[level],'sameInput':equal,'default':[258,285] if level=='L0' else [1,min(35,len(n[level]['rows'])) or 1],
              'note':('同一份正式L0：5724根；258–285对应原始root L0的259–286。前后均为完整重算结果，不按显示窗口重新划分。' if level=='L0' else '本层输入相同。' if equal else '各版本从原始L0独立递归生成，本层价格与来源已变化；默认按root L0来源对齐，不把同号seg当作同一结构。')}
    for key,folder,name in [('before',a.before,bn),('after',a.after,nn)]:
        q=load(folder/'fixed/payload.json');aa=load(folder/'fixed/audit.json');cases.setdefault('fixedL0',{'label':'固定原始 L0 · 5727根','sameInput':True,'default':[259,286],'note':'完整原始5727根输入，未做正式入口适配。原始编号与正式L0编号不同；本页不混用两种口径。'})[key]=enriched(q['segments'],q['final_units'],aa,name+' · 固定L0')
        q=load(folder/'L4_readonly/payload.json');aa=load(folder/'L4_readonly/audit.json');cases['L4'][key]=enriched(q['segments'],q['final_units'],aa,name+' · L4只读')
    cases['L4']['note']+=' 正式递归止于L4；图中的L4自身分组只读，不输出L5。'
    bs=load(a.before/'full/summary.json');ns=load(a.after/'full/summary.json')
    summary={key:{'counts':s['level_counts'],'passed':s['contract_passed'],'errors':s['contract_error_count'],'quality':s['quality_gate']} for key,s in [('before',bs),('after',ns)]}
    focus={key:[u for u in cases['L0'][key]['units'] if u['e']>=258 and u['s']<=285] for key in ['before','after']}
    assert [(u['s'],u['e'])for u in focus['before']]==[(258,262),(263,265),(266,268),(269,285)]
    assert [(u['s'],u['e'])for u in focus['after']]==[(258,266),(267,285)]
    assert cases['L0']['sameInput']
    tests={'new':read_xml(a.after/'new_tests.xml'),'selected_before':read_xml(a.before/'regression.xml'),'selected_after':read_xml(a.after/'regression.xml')}
    oldfails=set(tests['selected_before']['failure_ids']);newfails=set(tests['selected_after']['failure_ids']);tests['new_failure_ids']=sorted(newfails-oldfails);tests['resolved_failure_ids']=sorted(oldfails-newfails)
    obj={'schema':'v20_role_alternatives_review_v1','symbol':'XAUUSD','cases':cases,'summary':summary,'tests':tests,'focus':focus,
         'provenance':{'before_rule':bs['rule_version'],'after_rule':ns['rule_version'],'input_sha256':ns['input_sha256'],'source_sha256':ns['source_sha256'],
         'input_path':'delivery/tests/fixtures/ver9_xauusd_l0.json','quote_time':'按保存的原始报价时间展示，不擅自换时区。本层横轴按seg等距。',
         'role_policy':'存在一套同一角色分解通过结构与三类点检查；未采用解释不跨解释否决。实际中枢极值从源数据重算。',
         'unchanged':['端点双端极值/首末单根全幅','左侧最早合法极值起点','覆盖与后缀可行性','最少完整走势数','同分从左到右完整延伸','确认与递归上限'],
         'synchronized':['全部合法首核心和后继核心搜索','同一解释结构与三类点联合核验','快捷拒绝须覆盖可行替代解释','尾部已确认结构不可被生成中隐藏','独立审计重算选中解释'],
         'scope':'同一份保存XAUUSD样本：固定原始L0、正式L0到L4、L4只读；不是所有品种或永不重绘的证明'}}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':')),encoding='utf-8');print(a.output,a.output.stat().st_size)
if __name__=='__main__':main()
