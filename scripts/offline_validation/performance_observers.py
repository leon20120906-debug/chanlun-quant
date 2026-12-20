"""Low-frequency, return-preserving observers for the offline full runner.

No audit builder, receipt-key builder, role/BSP function or cache context is
replaced. Public audit counters are sampled in the caller's existing context.
The timed helper totals are inclusive; their exclusive totals subtract nested
timed helpers. Neither total is added to the already measured run wall clock.
"""
from __future__ import annotations

from collections import defaultdict
from functools import wraps
import time


class PerformanceObservers:
    HELPERS = (
        '_graph_view', '_close_dependency_roots', '_outside_gate',
        '_affected_requests', '_targeted_entry', '_targeted_boundary_snapshots',
        '_boundary_snapshot_gate', '_full_projection_geometry', '_local_gate',
    )
    MAJOR_EVENTS = frozenset((
        'level_full_start', 'level_full_end', 'candidate_start', 'candidate_end',
        'level_finalized', 'targeted_upper_comparison_start',
        'targeted_upper_comparison_end',
    ))

    def __init__(self, *, upper_module, audit_module, staged_module, emit, save):
        self.upper = upper_module
        self.audit = audit_module
        self.staged = staged_module
        self.emit = emit
        self.save = save
        self.current_attempt = None
        self.current_level = None
        self.stack = []
        self.stats = defaultdict(lambda: {
            'calls': 0, 'exceptions': 0, 'inclusive_seconds': 0.0,
            'exclusive_seconds': 0.0, 'max_seconds': 0.0,
        })
        self.snapshots = []
        self.last_audit_work = {}
        self.installed = []

    def install(self):
        for name in self.HELPERS:
            original = getattr(self.upper, name, None)
            if not callable(original):
                continue
            setattr(self.upper, name, self._wrap(name, original))
            self.installed.append(name)

    def _wrap(self, name, original):
        @wraps(original)
        def measured(*args, **kwargs):
            phase = self.staged.active_staged_phase() or {}
            key = (name, str(self.current_level or phase.get('level') or ''),
                   str(phase.get('mode') or ''), str(self.current_attempt or ''))
            frame = {'children': 0.0}
            self.stack.append(frame)
            started = time.perf_counter()
            failed = False
            try:
                return original(*args, **kwargs)
            except BaseException:
                failed = True
                raise
            finally:
                elapsed = time.perf_counter() - started
                self.stack.pop()
                if self.stack:
                    self.stack[-1]['children'] += elapsed
                item = self.stats[key]
                item['calls'] += 1
                item['exceptions'] += int(failed)
                item['inclusive_seconds'] += elapsed
                item['exclusive_seconds'] += max(0.0, elapsed - frame['children'])
                item['max_seconds'] = max(item['max_seconds'], elapsed)
        return measured

    def observe_staged(self, event):
        name = event.get('event')
        if name == 'candidate_start':
            self.current_attempt = event.get('attempt_id')
        if name in ('level_full_start', 'candidate_start', 'level_finalized'):
            self.current_level = event.get('level')
        if name in self.MAJOR_EVENTS:
            getter = getattr(self.audit, 'independent_audit_cache_work', None)
            if callable(getter):
                work = getter()
                if work:
                    self.last_audit_work = work
            item = {
                'event': name, 'level': event.get('level'),
                'attempt_id': event.get('attempt_id') or self.current_attempt,
                'audit_cache_work': self.last_audit_work,
            }
            self.snapshots.append(item)
            self.emit({'kind': 'performance_snapshot', **item})
            if name in ('candidate_end', 'level_finalized'):
                self.save('performance_observers.json', self.snapshot())
        if name == 'candidate_end':
            self.current_attempt = None

    def snapshot(self):
        return {
            'schema_version': 'full_run_performance_observers_v1',
            'installed_helpers': self.installed,
            'audit_counters_api': 'final_walk_audit.independent_audit_cache_work',
            'audit_builders_or_cache_keys_replaced': False,
            'timing_basis': 'Helper inclusive and exclusive seconds; nested helpers are subtracted only in exclusive_seconds. These are nested within normal candidate/upper/run timings.',
            'last_audit_cache_work': self.last_audit_work,
            'stage_snapshots': self.snapshots,
            'helper_totals': [
                {'function': key[0], 'level': key[1], 'phase': key[2],
                 'attempt_id': key[3] or None, **value}
                for key, value in sorted(self.stats.items())
            ],
        }
