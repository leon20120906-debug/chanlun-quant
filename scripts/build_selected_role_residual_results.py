"""Compare actual full-source V6/V7 results around residual 4149; never classify."""
import json,math
from PIL import Image,ImageDraw
from build_third_bsp_change_visuals import draw_panel
from build_rule_change_visuals import ROOT,BG,BLUE,GREEN,ORANGE,INK,MUTED,text,paragraph

def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))

def main():
    before=ROOT/'var/ver9_structural_endpoints_l0'
    after=ROOT/'var/ver9_selected_role_bsp_full'
    summaries=[read(p/'summary.json') for p in (before,after)]
    payloads=[read(before/'l0_payload.json'),read(after/'analysis_report.json')['levels'][0]['payload']]
    assert summaries[0]['source_file_sha256']==summaries[1]['source_file_sha256']
    rows=payloads[1]['segments']
    assert [(r['idx'],r['p1'],r['p2']) for r in payloads[0]['segments']]==[(r['idx'],r['p1'],r['p2']) for r in rows]
    assert any(u['unit_type']=='residual' and u['start_seg_idx']==4149 for u in payloads[0]['final_units'])
    assert any(u['unit_type']=='walk' and u['start_seg_idx']<=4149<=u['end_seg_idx'] for u in payloads[1]['final_units'])
    ends=[{u['end_seg_idx'] for u in p['final_units']} for p in payloads]
    common=ends[0]&ends[1]
    begin=max(e for e in common if e<4139)+1
    end=min(e for e in common if e>=4159)
    visible=[r for r in rows if begin<=r['idx']<=end]
    lo=math.floor(min(r['low'] for r in visible)/20)*20
    hi=math.ceil(max(r['high'] for r in visible)/20)*20
    im=Image.new('RGB',(1900,1650),BG);d=ImageDraw.Draw(im)
    text(d,(65,32),'5727 段完整输入｜4149 从残段恢复为正式走势成员',42)
    text(d,(65,107),f'同一完整输入、相同横纵坐标；展示 {begin}–{end}，两端均为共同分区边界。',27,MUTED)
    text(d,(65,154),'灰线＝原始 seg；粗线＝实际输出；绿框＝实际选中的中枢；橙色＝未归类残段。',27,MUTED)
    for i,(p,color,label) in enumerate(zip(payloads,[BLUE,GREEN],['修改前 V6：中间分区约束被永久保留，4149 无法归类','修改后 V7：候选按自身实际角色检查，再一次求解最少分区'])):
        units=[u for u in p['final_units'] if u['end_seg_idx']>=begin and u['start_seg_idx']<=end]
        roles=[{'local_range':[u['start_seg_idx'],u['end_seg_idx']],'role_payload':u.get('l0_whole_priority_role_facts',{})} for u in units if u['unit_type']=='walk']
        draw_panel(d,base=220+510*i,rows=rows,units=units,roles=roles,begin=begin,end=end,lo=lo,hi=hi,title=label,color=color,events=[])
    ranges='；'.join(f"{u['start_seg_idx']}–{u['end_seg_idx']} {'上升' if u['direction']=='up' else '下降'}" for u in payloads[1]['final_units'] if u['unit_type']=='walk' and u['start_seg_idx']<=4152 and u['end_seg_idx']>=4139)
    paragraph(d,(65,1240),'V7 完整输入实际分区：'+ranges+'。\n九成员升级、DD/GG 跨解释保护继续生效；没有将 4149 隐藏为 pending 或单段走势。',1760,27,INK)
    text(d,(65,1360),'修改前：'+str(payloads[0]['rule_version']),22,MUTED)
    text(d,(65,1402),'修改后：'+str(payloads[1]['rule_version']),22,MUTED)
    text(d,(65,1444),'数据：delivery/tests/fixtures/ver9_xauusd_l0.json；前图为 V6 L0 输出，后图取 V7 full 的实际 L0 层。',22,MUTED)
    text(d,(65,1486),'两图都是完整 5727 段计算后的局部展示，不是局部窗口重算。',24,GREEN)
    text(d,(65,1530),'源文件 SHA256：'+summaries[1]['source_file_sha256'],22,MUTED)
    text(d,(65,1574),'V7 算法指纹：'+summaries[1]['algorithm_revision'],20,MUTED)
    out=ROOT/'var/ver9_third_bsp_visuals/13-v7-full-4149-actual-before-after.png'
    im.save(out);print(out)

if __name__=='__main__':main()
