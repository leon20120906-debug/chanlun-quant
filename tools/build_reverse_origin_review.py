"""Build the offline HTML from newly assembled, actually computed review data."""
from pathlib import Path
import argparse,json
ROOT=Path(__file__).resolve().parents[1]
def main():
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,default=ROOT/'review/reverse_origin_data.json');p.add_argument('--output',type=Path,default=ROOT/'review/V20_反向破起点_划分对照.html');a=p.parse_args()
    data=json.loads(a.data.read_text());assert data['schema']=='v20_reverse_origin_review_v1'
    html=(ROOT/'tools/reverse_origin_review_template.html').read_text();library=(ROOT/'tools/plotly.min.js').read_text()
    payload=json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('</','<\\/')
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(html.replace('__PLOTLY__',library).replace('__DATA__',payload));print(a.output,a.output.stat().st_size)
if __name__=='__main__':main()
