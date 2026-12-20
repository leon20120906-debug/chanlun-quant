"""Frozen V24 target windows and deterministic lower-source closure for V26.

This module carries per-run evidence, never global stock-specific rules. Callers
must provide one verified baseline. Context is isolated per process/task.
"""
from __future__ import annotations
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
from typing import Any, Mapping, Sequence

_ACTIVE: ContextVar[dict[str, Any] | None] = ContextVar('v26_tail_scope', default=None)
_COLD_FULL: ContextVar[bool] = ContextVar('v30_cold_full_initialization', default=False)
_RULE_CHANGE_REBASELINE: ContextVar[bool] = ContextVar(
    'rule_change_rebaseline', default=False
)


@contextmanager
def use_rule_change_rebaseline(*, enabled: bool):
    """Temporarily allow one verified rule-change run to rebuild all history."""
    token = _RULE_CHANGE_REBASELINE.set(bool(enabled))
    try:
        yield
    finally:
        _RULE_CHANGE_REBASELINE.reset(token)


def rule_change_rebaseline_enabled() -> bool:
    """Return the task-local rebaseline switch without changing process env."""
    return bool(_RULE_CHANGE_REBASELINE.get())

@contextmanager
def use_cold_full_initialization(*, enabled: bool):
    """Scope only a caller-verified first full run without formal history."""
    token = _COLD_FULL.set(bool(enabled))
    try:
        yield
    finally:
        _COLD_FULL.reset(token)

def _time(value: Any) -> str:
    return str(value or '').replace('.', '-').replace('T', ' ').removesuffix('Z')

def geometry(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (_time(row.get('t1')), float(row.get('p1', 0)), _time(row.get('t2')), float(row.get('p2', 0)), row.get('is_sure') is not False)

def roots(row: Mapping[str, Any], level: str) -> list[int]:
    values = row.get('source_root_l0_segment_indices') or []
    if not values and level == 'L0':
        values = [row['idx']]
    return [int(v) for v in values]

def revision(value: Any) -> str:
    return 'sha256:' + hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()

def make_tail_scope_plan(
    manifest: Mapping[str, Any],
    level_segments: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    root_l0_index_offset: int = 0,
    projection_watch_segments: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Recover root identities by verified formal walk-to-output projection."""
    root_l0_index_offset = int(root_l0_index_offset)
    if root_l0_index_offset < 0:
        raise ValueError('root L0 index offset cannot be negative')
    levels: dict[str, dict[str, Any]] = {}
    baseline_rows_by_level: dict[str, list[dict[str, Any]]] = {}
    formal = manifest['coordinate_context']['formal']['levels']
    mapping_count = 0
    for number in range(5):
        level = f'L{number}'
        rows = []
        for idx, original in enumerate(level_segments[level], 1):
            row = dict(original)
            row.update(idx=idx, direction='up' if float(row['p2']) > float(row['p1']) else 'down')
            rows.append(row)
        baseline_rows_by_level[level] = [dict(row) for row in rows]
        if number == 0:
            for row in rows:
                row['source_root_l0_segment_indices'] = [
                    int(row['idx']) + root_l0_index_offset
                ]
        else:
            previous = levels[f'L{number-1}']
            all_walks = [
                u for u in previous['units']
                if u['unit_type'] == 'walk' and u.get('is_sure') is not False
            ]
            source_unit_ids = [row.get('source_final_unit_id') for row in rows]
            if rows and all(value is not None for value in source_unit_ids):
                walks_by_id = {
                    int(walk['final_unit_id']): walk
                    for walk in all_walks
                    if walk.get('final_unit_id') is not None
                }
                if len(walks_by_id) != len(all_walks):
                    raise ValueError(f'{level}: formal source unit identities are ambiguous')
                mapped_ids = [int(value) for value in source_unit_ids]
                if len(set(mapped_ids)) != len(mapped_ids):
                    raise ValueError(f'{level}: formal output repeats a source unit identity')
                try:
                    walks = [walks_by_id[value] for value in mapped_ids]
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError(
                        f'{level}: formal output references an unknown source unit'
                    ) from exc
                unmapped_ids = set(walks_by_id) - set(mapped_ids)
                watch_rows = list(
                    (projection_watch_segments or {}).get(level) or []
                )
                for unit_id in unmapped_ids:
                    watch_matches = [
                        row for row in watch_rows
                        if row.get('source_final_unit_id') is not None
                        and int(row['source_final_unit_id']) == unit_id
                        and row.get('is_sure') is False
                    ]
                    if len(watch_matches) != 1:
                        raise ValueError(
                            f'{level}: unmapped source unit lacks one verified '
                            'unconfirmed projector output'
                        )
                    walk = walks_by_id[unit_id]
                    indices = [int(value) for value in walk['segment_indices']]
                    baseline_source_rows = [
                        baseline_rows_by_level[f'L{number-1}'][value - 1]
                        for value in indices
                    ]
                    expected_roots = [
                        root
                        for source_row in baseline_source_rows
                        for root in roots(source_row, f'L{number-1}')
                    ]
                    watch_row = watch_matches[0]
                    expected_geometry = geometry(dict(
                        t1=baseline_source_rows[0]['t1'],
                        p1=baseline_source_rows[0]['p1'],
                        t2=baseline_source_rows[-1]['t2'],
                        p2=baseline_source_rows[-1]['p2'],
                        is_sure=False,
                    ))
                    if (
                        geometry(watch_row) != expected_geometry
                        or roots(watch_row, level) != expected_roots
                        or str(watch_row.get('direction') or '').lower()
                        != str(walk.get('direction') or '').lower()
                    ):
                        raise ValueError(
                            f'{level}: unconfirmed projector output identity mismatch'
                        )
            else:
                walks = all_walks
            if len(walks) != len(rows):
                raise ValueError(f'{level}: formal source/output count mismatch')
            for row, walk in zip(rows, walks):
                indices = [int(v) for v in walk['segment_indices']]
                first, last = previous['rows'][indices[0]-1], previous['rows'][indices[-1]-1]
                expected = dict(t1=first['t1'],p1=first['p1'],t2=last['t2'],p2=last['p2'],is_sure=True)
                if geometry(row) != geometry(expected):
                    raise ValueError(f'{level} seg{row["idx"]}: source geometry mismatch')
                row['source_root_l0_segment_indices'] = [v for i in indices for v in previous['rows'][i-1]['source_root_l0_segment_indices']]
                row['source_level_local_indices'] = indices
                row['source_final_unit_id'] = walk['final_unit_id']
                mapping_count += 1
        units = [dict(u) for u in formal[level]['final_units']]
        completed_walks = [
            u for u in units
            if u['unit_type'] == 'walk' and u.get('is_sure') is not False
        ]
        tail_walks = completed_walks[-3:]
        if tail_walks:
            tail_start = int(tail_walks[0]['segment_indices'][0])
            tail = [
                u for u in units
                if u['unit_type'] in ('walk', 'boundary_pending')
                and int(u['segment_indices'][0]) >= tail_start
            ]
        else:
            tail = [
                u for u in units
                if u['unit_type'] == 'boundary_pending'
            ]
        own_start = int(tail[0]['segment_indices'][0]) if tail else None
        own_root = min(rows[own_start-1]['source_root_l0_segment_indices']) if own_start else None
        levels[level] = dict(
            rows=rows,
            units=units,
            original_tail_units=tail,
            original_tail_completed_walk_count=len(tail_walks),
            original_tail_pending_count=sum(
                u['unit_type'] == 'boundary_pending' for u in tail
            ),
            original_window_start_seg_idx=own_start,
            original_window_root_start=own_root,
        )
    for number in range(4):
        level = f'L{number}'
        data = levels[level]
        contributors = [{'level':f'L{k}','root_start':levels[f'L{k}']['original_window_root_start']} for k in range(number,4) if levels[f'L{k}']['original_window_root_start'] is not None]
        if not contributors:
            data.update(effective_root_start=None,baseline_window_start_seg_idx=None,baseline_prefix_units=[])
            continue
        anchor = min(item['root_start'] for item in contributors)
        matches = [r for r in data['rows'] if min(r['source_root_l0_segment_indices']) == anchor]
        if len(matches) != 1:
            raise ValueError(f'{level}: source closure root {anchor} does not align with an input atom')
        start = matches[0]['idx']
        crosses = [u for u in data['units'] if u['segment_indices'][0] < start <= u['segment_indices'][-1]]
        if crosses:
            raise ValueError(f'{level}: source closure crosses a baseline unit')
        data.update(effective_root_start=anchor,baseline_window_start_seg_idx=start,baseline_prefix_units=[u for u in data['units'] if u['segment_indices'][-1]<start],scope_contributors=contributors)
    plan = dict(
        schema_version='v27_last_three_completed_plus_pending_source_closure_v2',
        baseline_manifest_revision=manifest['revision'],
        baseline_algorithm_revision=manifest['algorithm_revision'],
        root_l0_index_offset=root_l0_index_offset,
        verified_projection_mapping_count=mapping_count,
        levels=levels,
    )
    plan['scope_revision'] = revision(plan)
    return plan


def make_rule_change_rebaseline_plan(
    manifest: Mapping[str, Any],
    level_segments: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    root_l0_index_offset: int = 0,
    projection_watch_segments: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Bind a verified old bundle while making the whole current domain mutable.

    ``make_tail_scope_plan`` performs the existing formal projection/source
    verification.  The rebaseline marker changes only how that verified plan
    resolves against current inputs: no old cut, prefix or retained edge is
    reused by the new rule.
    """
    plan = make_tail_scope_plan(
        manifest,
        level_segments,
        root_l0_index_offset=root_l0_index_offset,
        projection_watch_segments=projection_watch_segments,
    )
    plan['schema_version'] = 'rule_change_full_history_rebaseline_v1'
    plan['rule_change_rebaseline'] = True
    plan['scope_revision'] = revision({
        key: value for key, value in plan.items() if key != 'scope_revision'
    })
    return plan

@contextmanager
def use_tail_scope(plan: Mapping[str, Any]):
    state = {'plan':dict(plan),'resolutions':{}}
    token = _ACTIVE.set(state)
    try:
        yield state
    finally:
        _ACTIVE.reset(token)

def tail_scope_memo_binding() -> tuple[bool, bool, Mapping[str, Any] | None]:
    """Identify the active classifier scope, without accumulated resolutions."""
    state = _ACTIVE.get()
    return _COLD_FULL.get(), _RULE_CHANGE_REBASELINE.get(), state["plan"] if state is not None else None


def current_tail_scope_resolution(level: str) -> Mapping[str, Any] | None:
    state = _ACTIVE.get()
    return state['resolutions'].get(level) if state is not None else None


def retained_source_edge_matches(rows: Sequence[Mapping[str, Any]], edge: Mapping[str, Any], level: str) -> bool:
    """Recheck a retained historical cut against current full source identity."""
    by_idx = {int(row['idx']): row for row in rows}
    try:
        a,b=int(edge['start_seg_idx']),int(edge['end_seg_idx'])
        chunk=[by_idx[i] for i in range(a,b+1)]
        expected_roots=[int(v) for v in edge['source_root_l0_segment_indices']]
        current_roots=[v for row in chunk for v in roots(row,level)]
        if not chunk or current_roots!=expected_roots or not expected_roots:
            return False
        if max(expected_roots)>=int(edge['original_target_window_root_start']):
            return False
        if int(edge['baseline_end_seg_idx'])>=int(edge['original_target_window_start_seg_idx']):
            return False
        if any(row.get('is_sure') is False for row in chunk):
            return False
        actual=geometry(dict(t1=chunk[0]['t1'],p1=chunk[0]['p1'],t2=chunk[-1]['t2'],p2=chunk[-1]['p2'],is_sure=True))
        return actual==tuple(edge['baseline_geometry']) and edge['direction']==('up' if float(chunk[0]['p2'])>float(chunk[0]['p1']) else 'down')
    except (KeyError,TypeError,ValueError,IndexError):
        return False

def resolve_tail_scope(rows: Sequence[Mapping[str, Any]], base_level: str) -> dict[str, Any] | None:
    state = _ACTIVE.get()
    level = str(base_level).upper()
    if level not in ('L0','L1','L2','L3'):
        return None
    if state is None:
        if not _COLD_FULL.get():
            return None
        # There is no frozen prefix on the first formal full initialization.
        # Reuse the existing new-level solver; every selected walk is audited.
        return dict(
            status='new_level', fixed_prefix_edges=[],
            fixed_historical_prefix_units=[], baseline_window_edges=[],
            retained_source_edges=[], errors=[],
            scope_evidence=dict(
                cold_full_initialization=True, new_level=True,
                original_tail_completed_walk_count=0, original_tail_pending_count=0,
                source_closure=True, input_prefix_unchanged=True,
                expanded_for_higher_target_sources=False, retained_source_edge_count=0,
            ),
        )
    plan = state['plan']; old = plan['levels'][level]
    if bool(plan.get('rule_change_rebaseline')):
        result = dict(
            status='new_level' if rows else 'not_applicable_empty',
            window_start_seg_idx=None,
            classification_domain_start_seg_idx=None,
            fixed_prefix_edges=[],
            fixed_historical_prefix_units=[],
            baseline_window_edges=[],
            retained_source_edges=[],
            errors=[],
            scope_evidence=dict(
                rule_change_rebaseline=True,
                all_current_source=True,
                old_partition_reused=False,
                source_closure=True,
                input_prefix_unchanged=True,
                expanded_for_higher_target_sources=False,
                retained_source_edge_count=0,
                baseline_dependency_unit_count=0,
                original_tail_completed_walk_count=int(
                    old.get('original_tail_completed_walk_count') or 0
                ),
                original_tail_pending_count=int(
                    old.get('original_tail_pending_count') or 0
                ),
                scope_revision=plan['scope_revision'],
                baseline_manifest_revision=plan['baseline_manifest_revision'],
                baseline_algorithm_revision=plan['baseline_algorithm_revision'],
                window_count_basis='full_current_source_after_rule_change',
            ),
        )
        if not rows:
            result['scope_evidence']['empty_current_level'] = True
        state['resolutions'][level] = result
        return result
    anchor = old.get('effective_root_start')
    evidence = {k:old.get(k) for k in ('original_window_start_seg_idx','original_window_root_start','effective_root_start','baseline_window_start_seg_idx','scope_contributors')}
    evidence.update(
        scope_revision=plan['scope_revision'],
        baseline_manifest_revision=plan['baseline_manifest_revision'],
        baseline_algorithm_revision=plan['baseline_algorithm_revision'],
        original_tail_unit_count=len(old['original_tail_units']),
        original_tail_completed_walk_count=int(
            old.get('original_tail_completed_walk_count') or 0
        ),
        original_tail_pending_count=int(
            old.get('original_tail_pending_count') or 0
        ),
        window_count_basis='last_three_completed_walks_plus_following_pending',
        source_closure=True,
    )
    result: dict[str, Any] = {'status':'resolved','window_start_seg_idx':None,'classification_domain_start_seg_idx':None,'fixed_prefix_edges':[],'scope_evidence':evidence,'errors':[]}
    if not rows:
        result.update(status='not_applicable_empty',fixed_historical_prefix_units=[],baseline_window_edges=[],retained_source_edges=[])
        evidence.update(empty_current_level=True,baseline_dependency_unit_count=0,retained_source_edge_count=0)
    elif not old.get('rows') and not old.get('units'):
        result.update(status='new_level',fixed_historical_prefix_units=[],baseline_window_edges=[],retained_source_edges=[])
        evidence.update(new_level=True,baseline_dependency_unit_count=0,retained_source_edge_count=0,input_prefix_unchanged=True,expanded_for_higher_target_sources=False)
    elif anchor is None:
        result.update(status='scope_unresolved',errors=['baseline_has_no_target_window'])
    else:
        indexed = [dict(r) for r in rows]
        missing = [int(r['idx']) for r in indexed if not roots(r,level)]
        if missing:
            result['errors'].append('missing_root_provenance')
        else:
            old_rows = list(old['rows'])
            old_first = old_rows[0]
            old_first_roots = tuple(roots(old_first, level))
            formal_head_matches = [
                row for row in indexed
                if tuple(roots(row, level)) == old_first_roots
                and geometry(row) == geometry(old_first)
            ]
            evidence['formal_head_binding'] = 'complete_source_identity'
            # The first source atom can itself be repartitioned when the
            # mutable range begins at that atom and there is no frozen input
            # prefix. Bind its unchanged origin, not its mutable endpoint.
            if (
                not formal_head_matches
                and level in ('L1', 'L2', 'L3')
                and int(anchor) == min(old_first_roots)
                and int(old['baseline_window_start_seg_idx']) == int(old_first['idx'])
                and not old['baseline_prefix_units']
                and old_first.get('is_sure') is not False
                and geometry(old_first)[0]
            ):
                formal_head_matches = [
                    row for row in indexed
                    if roots(row, level)[0] == min(old_first_roots)
                    and roots(row, level) == list(range(
                        roots(row, level)[0], roots(row, level)[-1] + 1
                    ))
                    and geometry(row)[:2] == geometry(old_first)[:2]
                    and row.get('is_sure') is not False
                    and (float(row['p2']) > float(row['p1']))
                    == (float(old_first['p2']) > float(old_first['p1']))
                ]
                if len(formal_head_matches) == 1:
                    evidence['formal_head_binding'] = 'mutable_source_origin_and_root_start'
            if len(formal_head_matches) != 1:
                result['errors'].append(
                    'baseline_formal_head_not_uniquely_present_in_current_input'
                )
                local_index_offset = 0
                leading_rows: list[Mapping[str, Any]] = []
            else:
                formal_head = formal_head_matches[0]
                local_index_offset = int(formal_head['idx']) - int(old_first['idx'])
                leading_rows = [
                    row for row in indexed
                    if int(row['idx']) < int(formal_head['idx'])
                ]
                if any(row.get('is_sure') is not False for row in leading_rows):
                    result['errors'].append(
                        'confirmed_input_before_baseline_formal_head'
                    )
            evidence['current_local_index_offset'] = int(local_index_offset)
            evidence['ignored_unconfirmed_physical_head_count'] = len(leading_rows)
            baseline_prefix_rows = old['rows'][:old['baseline_window_start_seg_idx']-1]
            actual_prefix_rows = [
                r for r in indexed
                if min(roots(r, level)) >= min(old_first_roots)
                and max(roots(r,level)) < anchor
            ]
            crosses = [r for r in indexed if min(roots(r,level))<anchor<=max(roots(r,level))]
            if crosses:
                result['errors'].append('current_atom_crosses_fixed_source_anchor')
            signatures = lambda rr: [(geometry(r),tuple(roots(r,level))) for r in rr]
            if signatures(actual_prefix_rows)!=signatures(baseline_prefix_rows):
                result['errors'].append('input_prefix_changed_before_fixed_source_anchor')
            matches = [r for r in indexed if min(roots(r,level))==anchor]
            if len(matches)!=1:
                result['errors'].append('fixed_source_anchor_not_present_in_current_formal_input')
            else:
                result['window_start_seg_idx']=int(matches[0]['idx'])
            old_active = [u for u in old['units'] if u['unit_type'] in ('walk','boundary_pending')]
            if old_active:
                old_head = old['rows'][int(old_active[0]['segment_indices'][0])-1]
                head_root = min(roots(old_head,level))
                head_matches = [r for r in indexed if min(roots(r,level))==head_root]
                if len(head_matches)==1:
                    result['classification_domain_start_seg_idx']=int(head_matches[0]['idx'])
                else:
                    result['errors'].append('baseline_classification_head_not_present')
            for u in old['baseline_prefix_units']:
                ids=[int(v) for v in u['segment_indices']]
                edge={'start_seg_idx':ids[0]+local_index_offset,'end_seg_idx':ids[-1]+local_index_offset,'unit_type':u['unit_type'],'direction':u.get('direction',''),'final_unit_id':u.get('final_unit_id')}
                if u['unit_type']=='walk': result['fixed_prefix_edges'].append(edge)
            result['fixed_historical_prefix_units'] = []
            for unit in old['baseline_prefix_units']:
                if unit['unit_type'] != 'historical_prefix_residual':
                    continue
                shifted = dict(unit)
                shifted['segment_indices'] = [
                    int(value) + local_index_offset
                    for value in unit['segment_indices']
                ]
                for key in ('start_seg_idx', 'end_seg_idx'):
                    if unit.get(key) is not None:
                        shifted[key] = int(unit[key]) + local_index_offset
                result['fixed_historical_prefix_units'].append(shifted)
            result['baseline_window_edges']=[{'start_seg_idx':int(u['segment_indices'][0])+local_index_offset,'end_seg_idx':int(u['segment_indices'][-1])+local_index_offset,'unit_type':u['unit_type'],'direction':u.get('direction','')} for u in old['units'] if u['segment_indices'][0]>=old['baseline_window_start_seg_idx']]
            retained=[]
            starts={min(roots(r,level)):pos for pos,r in enumerate(indexed)}
            ends={max(roots(r,level)):pos for pos,r in enumerate(indexed)}
            for unit in old['units']:
                ids=[int(v) for v in unit['segment_indices']]
                if unit['unit_type']!='walk' or ids[0]<old['baseline_window_start_seg_idx'] or ids[-1]>=old['original_window_start_seg_idx']:
                    continue
                source_rows=[old['rows'][i-1] for i in ids]
                rr=[v for row in source_rows for v in roots(row,level)]
                a,b=starts.get(rr[0]),ends.get(rr[-1])
                if a is None or b is None or a>b:continue
                first,last=source_rows[0],source_rows[-1]
                edge=dict(start_seg_idx=int(indexed[a]['idx']),end_seg_idx=int(indexed[b]['idx']),direction=unit['direction'],baseline_start_seg_idx=ids[0],baseline_end_seg_idx=ids[-1],source_root_l0_segment_indices=rr,baseline_geometry=list(geometry(dict(t1=first['t1'],p1=first['p1'],t2=last['t2'],p2=last['p2'],is_sure=True))),original_target_window_root_start=old['original_window_root_start'],original_target_window_start_seg_idx=old['original_window_start_seg_idx'],scope_revision=plan['scope_revision'],baseline_manifest_revision=plan['baseline_manifest_revision'],retention_semantics='unchanged_historical_cut_not_blanket_qualification_for_new_cuts')
                if retained_source_edge_matches(indexed,edge,level):retained.append(edge)
            result['retained_source_edges']=retained
            evidence['retained_source_edge_count']=len(retained)
            evidence['input_prefix_unchanged']=not any('prefix' in error for error in result['errors'])
            evidence['baseline_dependency_unit_count']=len(result['baseline_window_edges'])
            evidence['expanded_for_higher_target_sources']=old['baseline_window_start_seg_idx']<old['original_window_start_seg_idx']
            if result['errors']: result['status']='scope_unresolved'
    state['resolutions'][level]=result
    return result
