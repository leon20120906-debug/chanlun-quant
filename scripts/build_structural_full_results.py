"""Render frozen V4 and V7 full-1000 results without recomputing partitions."""
import json, math
from PIL import Image, ImageDraw
from build_third_bsp_change_visuals import draw_panel
from build_rule_change_visuals import ROOT, BG, BLUE, GREEN, INK, MUTED, text, paragraph


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def main():
    folders = [ROOT/'var/ver9_role_reallocation_1000', ROOT/'var/ver9_selected_role_bsp_1000']
    summaries = [read(p/'summary.json') for p in folders]
    payloads = [read(p/'analysis_report.json')['levels'][0]['payload'] for p in folders]
    assert summaries[0]['source_file_sha256'] == summaries[1]['source_file_sha256']
    rows = payloads[1]['segments']
    assert [(r['idx'],r['p1'],r['p2']) for r in payloads[0]['segments']] == [(r['idx'],r['p1'],r['p2']) for r in rows]
    ends = [{int(u['end_seg_idx']) for u in p['final_units']} for p in payloads]
    common = ends[0] & ends[1]
    begin = max(e for e in common if e < 592) + 1
    third = next(u for u in payloads[1]['final_units'] if u['unit_type']=='walk' and u['start_seg_idx']==607)
    third_end = int(third['end_seg_idx'])
    end = min(e for e in common if e >= third_end)
    actual_ranges = {(u['start_seg_idx'],u['end_seg_idx']) for u in payloads[1]['final_units'] if u['unit_type']=='walk'}
    assert {(599,603),(604,606)} <= actual_ranges
    global_third_end = int(next(r for r in rows if r['idx']==third_end)['source_global_idx'])
    visible = [r for r in rows if begin <= int(r['idx']) <= end]
    lo = math.floor(min(float(r['low']) for r in visible)/20)*20
    hi = math.ceil(max(float(r['high']) for r in visible)/20)*20
    rowmap = {int(r['idx']):r for r in rows}
    im = Image.new('RGB',(1900,1650),BG); d = ImageDraw.Draw(im)
    text(d,(65,32),'1000 段完整输入｜V4 与 V7 的实际分区对照',43)
    text(d,(65,107),f"同一输入、相同坐标；共同展示 global {rowmap[begin]['source_global_idx']}–{rowmap[end]['source_global_idx']}，两端均为共同分区边界。",27,MUTED)
    text(d,(65,154),'灰线＝原始 seg；粗线＝实际输出走势；绿框＝报告中实际选中的中枢。',27,MUTED)
    for index,(payload,color,label) in enumerate(zip(payloads,[BLUE,GREEN],['修改前 V4：冻结的完整 1000 段计算结果','修改后 V7：非极值终点参与完整覆盖与最少走势选择'])):
        units=payload['final_units']
        roles=[{'local_range':[u['start_seg_idx'],u['end_seg_idx']],'role_payload':u.get('l0_whole_priority_role_facts',{})} for u in units if u['unit_type']=='walk']
        draw_panel(d,base=220+510*index,rows=rows,units=units,roles=roles,begin=begin,end=end,lo=lo,hi=hi,title=label,color=color,events=[])
    paragraph(d,(65,1240),f'完整输入实际结果：5326–5330 上升；5331–5333 下降；5334–{global_third_end} 上升。\n'
              f'51 段局部输入中的 5334–5340，在 1000 段完整输入中结束于 {global_third_end}；不能把局部边界当成全局固定边界。',1760,28,INK)
    s=summaries[1]
    assert s['exact_once_coverage']
    audit=s['l0_audit']; contract=s['contract_validation']
    text(d,(65,1354),f"1000 段验证：{s['unit_type_counts']['walk']} 个 walk；恰好覆盖一次；L0 审计 {audit['fail_count']} 失败；契约 {contract['error_count']} 错误 / {contract['warning_count']} 警告。",26,GREEN)
    text(d,(65,1410),'修改前：'+str(payloads[0]['rule_version']),22,MUTED)
    text(d,(65,1452),'修改后：'+str(payloads[1]['rule_version']),22,MUTED)
    text(d,(65,1494),'来源：var/ver9_recent_1000_l0_l1/input_l0.json；角色与分区来自两版冻结的 analysis_report.json。',22,MUTED)
    text(d,(65,1536),'源文件 SHA256：'+s['source_file_sha256'],22,MUTED)
    text(d,(65,1578),'V7 算法指纹：'+s['algorithm_revision'],20,MUTED)
    out=ROOT/'var/ver9_third_bsp_visuals/12-v7-full-1000-actual-before-after.png'
    im.save(out)
    print(out)


if __name__=='__main__':
    main()
