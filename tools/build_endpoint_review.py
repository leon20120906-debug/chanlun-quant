"""Render a fully offline viewer from reviewed computation data (stdlib only)."""
from pathlib import Path
import argparse,json
ROOT=Path(__file__).resolve().parents[1]
def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--data',type=Path,default=ROOT/'review/review_data.json')
 p.add_argument('--output',type=Path,default=ROOT/'review/V20_新端点规则_划分对照.html')
 a=p.parse_args();data=json.loads(a.data.read_text(encoding='utf-8'))
 if data.get('schema')!='v20_endpoint_review_v1':raise ValueError('Unrecognized reviewed-data schema')
 template=(ROOT/'tools/endpoint_review_template.html').read_text(encoding='utf-8')
 js=(ROOT/'tools/plotly.min.js').read_text(encoding='utf-8')
 serialized=json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('</','<\\/')
 html=template.replace('__PLOTLY__',js).replace('__DATA__',serialized)
 a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(html,encoding='utf-8')
 print(a.output)
if __name__=='__main__':main()
