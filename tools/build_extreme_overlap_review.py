"""Build offline HTML from reviewed data; does NOT recompute market data."""
from pathlib import Path
import argparse,json
ROOT=Path(__file__).resolve().parents[1]
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--data',type=Path,default=ROOT/'review/extreme_overlap_data.json');p.add_argument('--output',type=Path,default=ROOT/'review/V20_极值seg与后序中枢重叠_划分对照.html');a=p.parse_args()
 data=json.loads(a.data.read_text());html=(ROOT/'tools/extreme_overlap_review_template.html').read_text();lib=(ROOT/'tools/plotly.min.js').read_text();html=html.replace('__PLOTLY__',lib).replace('__DATA__',json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('</','<\\/'));a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(html);print(a.output,a.output.stat().st_size)
if __name__=='__main__':main()
