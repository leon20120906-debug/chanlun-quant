"""Render actual saved V5 and V7 results; never hand-author computed boundaries."""
from pathlib import Path
import json
from PIL import Image, ImageDraw
from build_third_bsp_change_visuals import draw_panel
from build_rule_change_visuals import ROOT, BG, BLUE, GREEN, INK, MUTED, text, paragraph


def main():
    old_path=ROOT/'var/ver9_third_bsp_conflict/after.json'
    new_path=ROOT/'var/ver9_selected_role_bsp_evidence/after.json'
    old=json.loads(old_path.read_text(encoding='utf-8-sig'))
    new=json.loads(new_path.read_text(encoding='utf-8-sig'))
    a,b=old['cases'][0],new['cases'][0]
    if a['rows'] != b['rows']:
        raise ValueError('Before/after rows must be identical')
    im=Image.new('RGB',(1900,1550),BG);d=ImageDraw.Draw(im)
    text(d,(65,32),'实际计算前后｜允许非极值终点，由合法完整分区选择',42)
    text(d,(65,101),'同一 5300–5350 输入；共同展示 5319–5340；上下图使用相同横纵坐标。',27,MUTED)
    text(d,(65,151),'灰线＝原始 seg；粗线＝输出分区；绿框＝实际选中的中枢；橙色＝未归类单段。',26,MUTED)
    for i,(case,label,color) in enumerate([
        (a,'修改前 V5 草稿：强制切回全段极值，5326 未能归类',BLUE),
        (b,'修改后 V7：终点由结构合法性与全局分区目标决定',GREEN)]):
        roles=[{'local_range':r['range'],'role_payload':r['role_payload']} for r in case['selected_roles']]
        draw_panel(d,base=220+i*510,rows=case['rows'],units=case['partition'],roles=roles,
                   begin=5319,end=5340,lo=4000,hi=4160,title=label,color=color,events=[])
    focus=[u for u in b['partition'] if 5326<=int(u['start_seg_idx']) and int(u['end_seg_idx'])<=5340]
    expected={(5326,5330),(5331,5333),(5334,5340)}
    if not expected.issubset({(int(u['start_seg_idx']),int(u['end_seg_idx'])) for u in focus}):
        raise ValueError('Actual partition does not match the stated comparison caption')
    actual='；'.join(f"{u['start_seg_idx']}–{u['end_seg_idx']} ({u['unit_type']})" for u in focus)
    paragraph(d,(65,1240),'实际输出：'+actual+'。\n'
              '5330 终点 4089.40 低于此前 5326 的 4091.03；本次程序实际选中了这个非极值终点。',1750,27,INK)
    text(d,(65,1347),'版本：'+str(old['rule_version']),22,MUTED)
    text(d,(65,1390),'版本：'+str(new['rule_version']),22,MUTED)
    text(d,(65,1435),'同一数据来源：delivery/tests/fixtures/ver9_xauusd_l0.json；V5 / V7 均保存完整角色和分区证据。',22,MUTED)
    text(d,(65,1480),'源文件 SHA256：'+str(a['source_sha256']),22,MUTED)
    out=ROOT/'var/ver9_third_bsp_visuals/15-v7-local-nonextreme-actual-before-after.png'
    im.save(out)
    print(out)


if __name__=='__main__':
    main()
