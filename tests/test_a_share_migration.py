from __future__ import annotations
import sys
import subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from _paths import add_project_paths
add_project_paths()
from a_share_scanner.migration import copy_cache_with_inventory, copy_stock_universe

def test_migration_ordinary_copy_inventory(tmp_path: Path):
 src=tmp_path/'src';dst=tmp_path/'dst';(src/'5M').mkdir(parents=True)
 (src/'5M'/'sh_600000.json').write_text('{"rows":[]}',encoding='utf-8')
 inv=copy_cache_with_inventory(src,dst,inventory_path=tmp_path/'inventory.json')
 assert inv['file_count']==1 and inv['files'][0]['sha256']
 uni=tmp_path/'u.csv'; uni.write_text('symbol,name\nsh.600000,A\n')
 copied=copy_stock_universe(uni,tmp_path/'u2.csv')
 assert copied['copy_mode']=='ordinary_copy' and (tmp_path/'u2.csv').read_text()==uni.read_text()


def test_migration_cli_requires_5018_unless_explicit_test_count(tmp_path: Path):
 src = tmp_path / 'src'; (src / '5M').mkdir(parents=True)
 (src / '5M' / 'sh_600000.json').write_text('{"rows": []}', encoding='utf-8')
 script = ROOT / 'scripts' / 'a_share' / 'migrate_production_data.py'
 rejected = subprocess.run(
  [sys.executable, str(script), '--source-cache', str(src), '--destination-cache', str(tmp_path / 'dst'), '--expected-count', '1'],
  capture_output=True, text=True,
 )
 assert rejected.returncode != 0
 accepted = subprocess.run(
  [sys.executable, str(script), '--source-cache', str(src), '--destination-cache', str(tmp_path / 'dst-test'), '--expected-count', '1', '--allow-test-count'],
  capture_output=True, text=True,
 )
 assert accepted.returncode == 0
