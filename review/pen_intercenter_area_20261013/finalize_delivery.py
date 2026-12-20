import difflib,hashlib,json
from pathlib import Path
ROOT=Path(__file__).resolve().parent;REPO=ROOT.parents[1]
files=['rust_core/src/a_share_scanner/internal_prediction.py','rust_core/src/chan_bsp/online/l0_internal.py',
       'rust_core/src/chan_bsp/online/nesting_positioning.py','rust_core/src/a_share_scanner/l0_end_observer.py',
       'rust_core/src/a_share_scanner/report.py','rust_core/src/a_share_scanner/scanner.py',
       'rust_core/tests/test_mt5_whole_internal_targeted.py','tests/test_stock_l0_end_observer.py']
changes=[];diff=[]
for name in files:
    path=REPO/name;before=ROOT/'source_before'/name
    item={'file':str(path),'after_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
          'before_sha256':hashlib.sha256(before.read_bytes()).hexdigest() if before.exists() else None}
    if before.exists():
        assert before.read_bytes()!=path.read_bytes()
        diff.extend(difflib.unified_diff(before.read_text(encoding='utf-8').splitlines(True),
                                        path.read_text(encoding='utf-8').splitlines(True),fromfile='before/'+name,tofile='after/'+name))
    changes.append(item)
(ROOT/'source_changes.json').write_text(json.dumps(changes,ensure_ascii=False,indent=2),encoding='utf-8')
(ROOT/'source_diff.patch').write_text(''.join(diff),encoding='utf-8')
v=json.loads((ROOT/'verification.json').read_text(encoding='utf-8'))
protected=json.loads((ROOT/'protected_hashes_before.json').read_text(encoding='utf-8-sig'))
assert all(hashlib.sha256(Path(x['Path']).read_bytes()).hexdigest().upper()==x['Hash'] for x in protected)
tests=json.loads((ROOT/'targeted_test_results.json').read_text(encoding='utf-8'))
assert tests['commands'][-1]['exit_status']==0 and tests['commands'][-1]['result'].startswith('9 passed')
v.update({'changed_files':changes,'targeted_tests':{'result':tests['commands'][-1]['result'],
          'command':tests['commands'][-1]['command'],'full_suite_run':False},
          'new_prediction_kind_summary_smoke':'passed','independent_readonly_review':{
              'status':'passed_no_remaining_actionable_findings','scope':'source_changes_437_prefix_binding_and_terminal_separation_42_protected_hashes_targeted_tests_and_figures',
              'resolved_findings':['new_kind_display_and_summary_counts','chart03_label_overlap_and_shared_time_axis']},
          'figures_visually_checked':['01_19_pens_historical_vs_terminal.png','02_causal_parent_membership.png','03_terminal_area_warning_clock.png'],
          'production_source_files_changed':6,'test_files_changed':2,'formal_pipeline_protected_file_count':len(protected),
          'formal_L0_L4_rules_changed':False,'runtime_config_changed':False,'real_broker_run':False,'real_MT5_written':False,'push_enabled':False})
(ROOT/'verification.json').write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')
report=ROOT/'report.html'
html=report.read_text(encoding='utf-8')
html+='<p>最终定向验证：9项通过；新预测类别统计直接验证通过。独立只读复核无剩余可行动缺陷，三张图片已检查。未运行完整测试套件、18品种或实盘broker。</p>'
html+='<p>实际修改文件：</p><ul>'+''.join('<li>'+x['file']+'</li>' for x in changes)+'</ul>'
html+='<p><a href="source_changes.json">修改文件与SHA</a> · <a href="source_diff.patch">6个源码文件实际差异</a> · <a href="targeted_test_results.json">定向测试命令和结果</a></p>'
report.write_text(html,encoding='utf-8')
print(json.dumps({'source_files':6,'test_files':2,'protected_unchanged':len(protected),'targeted_tests':v['targeted_tests']['result'],
    'replayed_prefixes':v['prefix_count'],'review':'passed','report':str(report)},ensure_ascii=False))
