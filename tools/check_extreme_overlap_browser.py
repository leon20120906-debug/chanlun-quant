from pathlib import Path
import json
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
html=(ROOT/'review/V20_极值seg与后序中枢重叠_划分对照.html').read_text()
out=ROOT/'review/browser_verification';out.mkdir(parents=True,exist_ok=True)
with sync_playwright() as p:
 b=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
 page=b.new_page(viewport={'width':1580,'height':1080},device_scale_factor=1)
 errors=[];requests=[];page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:requests.append(r.url))
 page.set_content(html,wait_until='load',timeout=60000)
 page.wait_for_function("document.getElementById('status').textContent.includes('已绘制')",timeout=30000)
 def ready():
  page.wait_for_timeout(150);page.wait_for_function("document.getElementById('status').textContent.includes('已绘制')")
 state={}
 state['default']=page.evaluate("({view:__review.state,left:document.getElementById('leftSequence').textContent,right:document.getElementById('rightSequence').textContent,title:document.title})")
 assert '924–932' in state['default']['right']
 page.locator('#charts').screenshot(path=str(out/'924-943_actual.png'))
 page.screenshot(path=str(out/'desktop.png'),full_page=False)
 page.click('#core');ready();state['fixed_window_full_result']=page.locator('#rightSequence').inner_text()
 page.locator('#charts').screenshot(path=str(out/'924-936_full_result.png'))
 page.click('#secondCase');ready();state['full_924_973']=page.locator('#rightSequence').inner_text();page.locator('#charts').screenshot(path=str(out/'924-973_actual.png'))
 page.click('#thirdCase');ready();state['partial_overlap']=page.locator('#rightSequence').inner_text();page.locator('#charts').screenshot(path=str(out/'45-57_partial_overlap.png'))
 for key in ['L1','L2','L3','L4','fixedL0','L0']:
  page.select_option('#caseSelect',key);ready();state[key]=page.evaluate("({a:__review.state.a,b:__review.state.b,root:__review.state.root,counts:document.getElementById('rightCount').textContent})")
 page.select_option('#caseSelect','fixedL0');ready();page.click('#all');ready();state['full_original_rows']=page.evaluate("document.getElementById('rightPlot').data[0].meta.source_segment_count");assert state['full_original_rows']==5727
 page.select_option('#caseSelect','L0');ready()
 page.evaluate("Plotly.relayout('rightPlot',{'xaxis.range':[923,936]})");ready();state['sync_x']=page.evaluate("({left:document.getElementById('leftPlot').layout.xaxis.range,right:document.getElementById('rightPlot').layout.xaxis.range})");assert state['sync_x']['left']==state['sync_x']['right']
 with page.expect_download() as d:page.click('#download')
 d.value.save_as(str(out/'export.json'));obj=json.loads((out/'export.json').read_text());assert obj['source']['after_rule'].endswith('_extreme_overlap')
 page.click('#focus');ready();page.locator('#anchorProof').screenshot(path=str(out/'local_and_global_proof.png'))
 page.set_viewport_size({'width':412,'height':915});page.wait_for_timeout(500);ready();page.screenshot(path=str(out/'mobile.png'),full_page=True)
 state['mobile_size']=page.evaluate("({client:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth})")
 assert state['mobile_size']['scroll']<=state['mobile_size']['client']
 state['page_errors']=errors;state['network_requests']=requests
 assert not errors
 assert not [r for r in requests if r.startswith(('http:','https:'))]
 (out/'browser_verification.json').write_text(json.dumps(state,ensure_ascii=False,indent=2))
 b.close();print(json.dumps(state,ensure_ascii=False,indent=2))
