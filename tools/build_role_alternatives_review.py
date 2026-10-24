"""Create an offline inspection HTML from verified role-alternative computation rows."""
from pathlib import Path
import argparse,json
ROOT=Path(__file__).resolve().parents[1]
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,default=ROOT/'review/role_alternatives_data.json')
    p.add_argument('--output',type=Path,default=ROOT/'review/V20_合法角色重解释_划分对照.html')
    a=p.parse_args();data=json.loads(a.data.read_text(encoding='utf-8'))
    if data.get('schema')!='v20_role_alternatives_review_v1':raise ValueError('Unexpected reviewed-data schema')
    template=(ROOT/'tools/role_alternatives_review_template.html').read_text(encoding='utf-8')
    plotly=(ROOT/'tools/plotly.min.js').read_text(encoding='utf-8')
    payload=json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('</','<\\/')
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(template.replace('__PLOTLY__',plotly).replace('__DATA__',payload),encoding='utf-8')
    print(a.output,a.output.stat().st_size)
if __name__=='__main__':main()
