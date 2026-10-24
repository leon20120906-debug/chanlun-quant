"""Verify the authorized V22 report-maintenance snapshot without replacing its baseline."""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def main():
    folder = ROOT/'release/v22_report_maintenance'
    current = json.loads((folder/'lock.json').read_text(encoding='utf-8'))
    failures = [name for name, expected in current['files'].items()
                if not (ROOT/name).is_file() or sha(ROOT/name) != expected]
    if failures:
        raise SystemExit('Changed or missing files: ' + ', '.join(failures))
    print(json.dumps({'passed': True, 'checked_files': len(current['files']),
                      'algorithm_revision': current['algorithm_revision'],
                      'unchanged_partition_files': current['unchanged_partition_files'],
                      'symbols': 18}, ensure_ascii=False))


if __name__ == '__main__':
    main()
