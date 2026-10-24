"""Assemble the actual front-extension before/after runs; no manual boundary edits."""
from __future__ import annotations
import argparse,json,hashlib,sys,xml.etree.ElementTree as ET
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from assemble_left_anchor_review import compact,bundle_sides,load

def read_xml(p):
    root=ET.parse(p).getroot();out={'passed':0,'failed':0,'errors':0,'skipped':0,'failure_ids':[],'error_ids':[]}
    for c in root.iter('testcase'):
        ident=c.get('classname','')+'::'+c.get('name','')
        if c.find('failure') is not None:out['failed']+=1;out['failure_ids'].append(ident)
        elif c.find('error') is not None:out['errors']+=1;out['error_ids'].append(ident)
        elif c.find('skipped') is not None:out['skipped']+=1
        else:out['passed']+=1
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--before',required=True,type=Path);p.add_argument('--after',required=True,type=Path)
    p.add_argument('--output',type=Path,default=ROOT/'review/front_extend_data.json')
    a=p.parse_args();bs=load(a.before/'full/bundle.json');ns=load(a.after/'full/bundle.json')
    b=bundle_sides(bs,'旧：三段更少优先');n=bundle_sides(ns,'新：前段合法延伸优先')
    cases={}
    for level in ['L0','L1','L2','L3','L4']:
        equal=bs['levels'][level]['segments']==ns['levels'][level]['segments']
        cases[level]={'label':'正式 '+level+(' · 164–178案例' if level=='L0' else ' · 本层只读审阅' if level=='L4' else ' · 全链重算'),
            'before':b[level],'after':n[level],'sameInput':equal,'default':[164,178] if level=='L0' else [1,min(35,len(n[level]['rows'])) or 1],
            'note':('同一份正式L0输入：5724根；本层164–178对应原始root L0的165–179。两边切口均为完整重算结果，未手工替换。' if level=='L0' else
                    '两版本层来源及价格完全相同。' if equal else '上层输入由各自下层重新生成；同号seg不一定对应同一结构，默认按原始root L0来源对齐。')}
    for side,folder,name in [('before',a.before,'旧：三段更少优先'),('after',a.after,'新：前段合法延伸优先')]:
        q=load(folder/'fixed/payload.json');au=load(folder/'fixed/audit.json')
        cases.setdefault('fixedL0',{'label':'固定原始 L0 · 5727根','sameInput':True,'default':[165,179],
             'note':'这是原始5727根固定输入；未做正式入口适配。与正式L0编号相差，不能混用。统计、审计均来自本轮实际独立重算。'})[side]=compact(q['segments'],q['final_units'],au,name+' · 固定L0')
        q=load(folder/'L4_readonly/payload.json');au=load(folder/'L4_readonly/audit.json')
        cases['L4'][side]=compact(q['segments'],q['final_units'],au,name+' · L4本层只读审阅')
    cases['L4']['note']+=' L4正式输出止于这一层；图中自身分组采用同一规则，只读审阅，不向上输出L5。'
    sb=load(a.before/'full/summary.json');sn=load(a.after/'full/summary.json')
    cb=load(a.before/'full/contract.json');cn=load(a.after/'full/contract.json')
    def focus(side):return [u for u in side['units'] if u['e']>=164 and u['s']<=178]
    fbefore=focus(b['L0']);fafter=focus(n['L0'])
    assert [(u['s'],u['e']) for u in fbefore]==[(164,170),(171,175),(176,178)]
    assert [(u['s'],u['e']) for u in fafter]==[(164,172),(173,175),(176,178)]
    assert bs['levels']['L0']['segments']==ns['levels']['L0']['segments']
    summary={'before':{'counts':sb['level_counts'],'passed':cb['passed'],'errors':len(cb.get('errors',[]))},
             'after':{'counts':sn['level_counts'],'passed':cn['passed'],'errors':len(cn.get('errors',[]))}}
    tests={'new':read_xml(a.after/'front_extend_tests.xml'),'selected_before':read_xml(a.before/'selected_tests.xml'),
           'selected_after':read_xml(a.after/'selected_tests.xml')}
    obj={'schema':'v20_front_extend_review_v1','symbol':'XAUUSD','cases':cases,'summary':summary,'tests':tests,
         'focus':{'before':fbefore,'after':fafter},
         'provenance':{'before_rule':sb['rule_version'],'after_rule':sn['rule_version'],'input_sha256':sn['input_sha256'],
            'source_sha256':sn['source_sha256'],'input_path':'delivery/tests/fixtures/ver9_xauusd_l0.json',
            'quote_time':'沿用原保存报价时间，未擅自换算时区；本层轴按seg等距。',
            'objective':['原覆盖/后缀可行性','完整走势总数最少','从左到右长度序列最大','原端点质量与平局条件'],
            'three_seg_count_is_objective':False,'head_policy':'保留此前最早合法方向极值起点识别','formal_output_stop':'L4',
            'scope':'固定原始L0、正式L0到L4全链重算、L4本层只读；仅此保存XAUUSD样本，不代表所有品种'}}
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    print(a.output,a.output.stat().st_size)
if __name__=='__main__':main()
