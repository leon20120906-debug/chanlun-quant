"""Capture bounded, same-input evidence for maximal-member role selection."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from capture_soft_endpoint_evidence import (
    ROOT, _capture_case, normalize_source, L0ThirdBspContext,
    RULE_VERSION, sidepath_algorithm_revision,
)


def main() -> None:
    output_dir = ROOT / 'var/ver9_member_extension_evidence'
    before = json.loads((output_dir / 'before.json').read_text(encoding='utf-8'))
    source = ROOT / 'delivery/tests/fixtures/ver9_xauusd_l0.json'
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    assert source_hash == before['source_sha256']
    rows = normalize_source(json.loads(source.read_text(encoding='utf-8'))['segments'])
    context = L0ThirdBspContext(rows)
    result = {
        'schema_version': 'ver9_member_extension_evidence_v1',
        'rule_version': RULE_VERSION,
        'algorithm_revision': sidepath_algorithm_revision(),
        'source': str(source.relative_to(ROOT)),
        'source_sha256': source_hash,
        'method': 'Same bounded domains and exact DP; complete 5727 source used only for BSP confirmation context. This is not a full-source partition.',
        'cases': [],
    }
    summary = []
    for old in before['cases']:
        start, end = old['domain']
        new = _capture_case(old['name'], start, end, all_rows=rows, third_bsp_context=context)
        assert old['rows'] == new['rows']
        assert old['confirmation_context'] == new['confirmation_context']
        result['cases'].append(new)
        def role_geometry(case):
            return [{'range': r['range'], 'centers': r['role_payload'].get('centers'),
                     'connector': r['role_payload'].get('connector_relative_offsets'),
                     'leave': r['role_payload'].get('leave_relative_offsets'),
                     'terminal_leave': r['role_payload'].get('terminal_leave_relative_offsets')}
                    for r in case['selected_roles']]
        summary.append({
            'name': new['name'], 'domain': new['domain'],
            'before_objective': old['objective'], 'after_objective': new['objective'],
            'partition_changed': old['partition'] != new['partition'],
            'roles_changed': old['selected_roles'] != new['selected_roles'],
            'role_geometry_changed': role_geometry(old) != role_geometry(new),
            'partition': new['partition'], 'audit_fail_count': new['audit']['fail_count'],
            'elapsed_seconds': new['elapsed_seconds'],
        })
        print(json.dumps(summary[-1], ensure_ascii=False), flush=True)
    (output_dir / 'after.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (output_dir / 'comparison.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'rule_version': RULE_VERSION, 'algorithm_revision': result['algorithm_revision'], 'case_count': len(summary)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
