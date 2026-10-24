"""Create or check the user-approved V22 source and result lock (no recompute)."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / 'release' / 'v22'
EXPECTED = 'sha256:8d0c38e12824c82a7290712655b5e2c15dd5e7b0eefb6893417da130c6e0e320'
SKIP = {'__pycache__', '.pytest_cache', '.git', '.venv', 'venv', 'node_modules', 'target', 'dist', 'build'}
SUFFIXES = {'.py', '.rs', '.mq5', '.mqh', '.toml', '.lock', '.json', '.yaml', '.yml', '.ini', '.cfg', '.cmd', '.ps1', '.sh', '.md', '.txt', '.html', '.js', '.css'}

def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()

def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

def sources():
    found = set()
    for folder in ['delivery/src', 'delivery/tests', 'delivery/config', 'delivery/scripts', 'delivery/mql', 'delivery/web', 'rust_core/src', 'rust_core/crates', 'rust_core/scripts', 'rust_core/script', 'rust_core/tests', 'rust_core/config', 'rust_core/config_sets', 'scripts', 'tools', 'tests', 'config']:
        for p in (ROOT / folder).rglob('*'):
            rel = p.relative_to(ROOT)
            if p.is_file() and p.suffix.lower() in SUFFIXES and not any(part in SKIP for part in rel.parts) and '.local.' not in p.name and not p.name.startswith('.env'):
                found.add(p)
    for folder in [ROOT, ROOT/'rust_core', ROOT/'delivery']:
        for p in folder.iterdir():
            if p.is_file() and (p.suffix.lower() in SUFFIXES or p.name in {'VERSION','LICENSE','LICENSE-APACHE'}):
                found.add(p)
    found.update(ROOT / p for p in ['var/ver9_v21_mt5_batch18/run_v21_batch.py', 'review/V22_规则需求.md', 'release/v22/RULES.md'])
    return sorted(found)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--create', action='store_true')
    action.add_argument('--check', action='store_true')
    args = parser.parse_args()
    os.environ['CHAN_L0_RULESET'] = 'ver9'
    os.environ['CHAN_L0_ENDPOINT_POLICY'] = 'legacy_compatible'
    sys.path.insert(0, str(ROOT/'delivery/src'))
    from chan_recursive_engine.pipeline.l0_whole_priority import rule_configuration
    from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
    assert sidepath_algorithm_revision() == EXPECTED, 'Algorithm differs from approved V22'
    lock_path = RELEASE/'lock.json'
    if args.create:
        if lock_path.exists():
            raise RuntimeError('Lock already exists; do not silently replace an approved baseline')
        RELEASE.mkdir(parents=True, exist_ok=True)
        source_files = {p.relative_to(ROOT).as_posix(): sha(p) for p in sources()}
        results = sorted((ROOT/'var/v22_full_18/evidence').glob('*/result.json'))
        assert len(results) == 18
        symbols=[]
        for p in results:
            d=json.loads(p.read_text(encoding='utf-8-sig'))
            contract=json.loads((p.parent/'contract.json').read_text(encoding='utf-8-sig'))
            bundle=json.loads((p.parent/'bundle.json').read_text(encoding='utf-8-sig'))
            assert d['algorithm_revision'] == EXPECTED and d['status']=='ready'
            assert contract['passed'] is True and contract['error_count']==0
            assert len(d['coverage'])==4 and all(x['exact_once'] is True for x in d['coverage'])
            runs=bundle['manifest']['level_runs']
            assert {x['level'] for x in runs}=={'L0','L1','L2','L3'}
            audits={x['level']:x['fallback_after']['fail_count'] for x in runs}
            assert all(value == 0 for value in audits.values())
            symbols.append({'symbol':d['symbol'],'level_counts':d['level_counts'],'formal_audit_failures':audits,'input_kind':'saved L0 segments, not OHLC candles'})
        preserved={p.relative_to(ROOT).as_posix():sha(p) for p in sorted((ROOT/'var/v22_full_18').rglob('*')) if p.is_file()}
        archive=RELEASE/'source.zip'
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as out:
            for name in source_files:
                out.write(ROOT/name,arcname=name)
        save(lock_path, {'schema':'v22_approved_baseline_v1','created_at_utc':datetime.now(timezone.utc).isoformat(),'algorithm_revision':EXPECTED,'configuration':rule_configuration(),'source_files':source_files,'result_files':preserved,'source_archive_sha256':sha(archive),'symbols':symbols,'note':'Source snapshot, not installed runtime; raw OHLC retention inventory is separate. No algorithm change or full recompute.'})
    lock=json.loads(lock_path.read_text(encoding='utf-8'))
    for group in ['source_files','result_files']:
        for name,digest in lock[group].items():
            assert sha(ROOT/name)==digest, f'Changed or missing: {name}'
    assert sha(RELEASE/'source.zip')==lock['source_archive_sha256']
    with zipfile.ZipFile(RELEASE/'source.zip') as archive:
        assert set(archive.namelist()) == set(lock['source_files'])
        for name,digest in lock['source_files'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest()==digest, name
    evidence={'passed':True,'source_count':len(lock['source_files']),'result_file_count':len(lock['result_files']),'symbol_count':len(lock['symbols']),'algorithm_revision':EXPECTED,'check':'current source + archive entries + all saved V22 result files SHA256; saved contracts, formal audit and coverage checked at creation','checked_at_utc':datetime.now(timezone.utc).isoformat()}
    save(RELEASE/'verification.json',evidence)
    print(json.dumps(evidence,ensure_ascii=False))

if __name__=='__main__':
    main()
