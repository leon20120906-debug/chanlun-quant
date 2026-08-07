from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import argparse, json
import csv
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2]
if str(ROOT/'scripts') not in sys.path: sys.path.insert(0,str(ROOT/'scripts'))
from _paths import add_project_paths
add_project_paths()
from a_share_scanner.migration import copy_cache_with_inventory, copy_stock_universe

def main(argv=None):
 p=argparse.ArgumentParser(description='Ordinary-copy A-share cache/universe migration with SHA256 inventory')
 p.add_argument('--source-cache',type=Path)
 p.add_argument('--destination-cache',type=Path)
 p.add_argument('--inventory',type=Path)
 p.add_argument('--source-universe',type=Path)
 p.add_argument('--destination-universe',type=Path)
 p.add_argument('--base-level',default='5M')
 p.add_argument('--expected-count',type=int,default=None)
 p.add_argument('--allow-test-count',action='store_true',help='explicitly override the production 5018-count contract')
 a=p.parse_args(argv)
 if a.allow_test_count:
  if a.expected_count is None or a.expected_count == 5018:
   p.error('--allow-test-count requires a non-production --expected-count')
  expected = a.expected_count
 else:
  # The migration CLI is a production boundary: a caller cannot silently
  # downgrade the inventory contract by passing a small expected count.
  if a.expected_count is not None and a.expected_count != 5018:
   p.error('production expected_count is fixed at 5018; pass --allow-test-count for fixtures')
  expected = 5018
 output={}
 universe_symbols = None
 if a.source_universe:
  with a.source_universe.open('r', encoding='utf-8-sig', newline='') as handle:
   universe_symbols = [str(row.get('symbol') or row.get('code') or '').strip().lower() for row in csv.DictReader(handle)]
 if a.source_cache and a.destination_cache:
  output['cache']=copy_cache_with_inventory(a.source_cache,a.destination_cache,base_level=a.base_level,inventory_path=a.inventory,expected_count=expected,universe_symbols=universe_symbols)
 if a.source_universe and a.destination_universe:
  output['universe']=copy_stock_universe(a.source_universe,a.destination_universe,expected_count=expected)
 if not output: p.error('provide cache or universe source/destination')
 print(json.dumps(output,ensure_ascii=False,indent=2)); return 0
if __name__=='__main__': raise SystemExit(main())
