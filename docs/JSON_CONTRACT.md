# JSON Contract

This document freezes the current JSON outputs for the compatibility refactor. The first refactor pass must preserve existing MT5 and A-share consumers while moving JSON construction into explicit analysis/data/consumer boundaries.

## MT5 drawing payloads

Files: `<stub>_L0.json`, `<stub>_L1.json`, `<stub>_L2.json`, `<stub>_L0_full.json`, `<stub>_L1_full.json`, `<stub>_L2_full.json`, `<stub>_combined.json`, `<stub>_combined_full.json`.

Shape:

```json
{
  "revision": "sha256:<hash>",
  "combined_date": "YYYY-MM-DD HH:MM:SS",
  "segment_count": 0,
  "segments": [
    {"name": "seg1", "t1": "YYYY-MM-DD HH:MM:SS", "p1": 0.0, "t2": "YYYY-MM-DD HH:MM:SS", "p2": 0.0, "color": "red", "is_sure": true}
  ]
}
```

Contract:
- `L0/L1/L2.json` are lightweight drawing files.
- `*_full.json` are full-layer drawing files.
- `combined.json` and `combined_full.json` are retained for compatibility; today they are L1 drawing payloads, not a multi-layer bundle.

## K-line cache payload

File: `<stub>_combined_klines.json`.

Contains symbol/base level metadata, requested/actual ranges, chunk metadata, update mode, and normalized OHLCV rows. This file is analysis input/cache, not a drawing contract.

## Provenance and groups

Files: `<stub>_segment_provenance.json`, `<stub>_L1_groups.json`, `<stub>_L2_groups.json`.

Contract:
- `segment_provenance.json` records mapping from generated L1/L2 segments back to source lower-level segments.
- `L1_groups.json` maps L0 groups to L1.
- `L2_groups.json` maps L1 groups to L2 and may include `expanded_to_l0`.

## BSP/EA retirement boundary

The legacy `<stub>_bsp_live.json`, `<stub>_bsp_flow.json`, and `<stub>_ea_signal.json` contracts are retired and are not produced or copied into the MT5 directory.

The new BSP implementation writes `<stub>_bsp_events.json` to the local official output only for rule verification and human audit. It is not an MT5 execution contract. MT5 reconnection will require a separately versioned contract after the new BSP system is accepted.

The official event bundle is an L1-centric trade contract: `trade_system.target_level=L1`, `locator_level=L0`, `trend_context_level=L2`, and `risk_context_levels=[L3,L4]`. L2 regime is center-defined while its current segment direction is exposed separately as phase. Non-L1 events are not eligible for the EA adapter.

### Local online BSP audit contract

The online causal layer is local-audit-only and writes:

- `online_state.json` (`chan_bsp_online_state_v1`)
- `current_decision.json`
- `market_structure_snapshot.json` (`chan_market_structure_snapshot_v1`)
- `open_setups.json`
- `signal_journal.jsonl`
- `outbox.jsonl`
- `historical_annotations.json`
- `realtime_first_class_anchor_ledger.json`
- `realtime_l0_trend_turn_anchor_ledger.json`
- `macd_early_warning_state.json`
- `macd_early_warning_journal.jsonl`
- `macd_early_warning_alerts.jsonl`
- `prefix_observations.jsonl`
- `prefix_review_snapshots.json`
- `prefix_replay_report.json`
- `online_manual_review.html`

The periodic sidepath runtime persists the same schema at
`<stub>_bsp_online_state.json`. This file remains local to the official output
directory and is not copied into the MT5 directory.
It also writes the current snapshot separately as
`<stub>_market_structure_snapshot.json`. The separate file and
`online_state.market_structure_snapshot` must be byte-equivalent JSON objects.
Neither file is included in `signal_payloads` or copied to MT5.
Its isolated warning observer persists
`<stub>_bsp_macd_early_warning_state.json`
(`chan_bsp_macd_early_warning_state_v1`) in the same local directory; the
prefix replay additionally splits its journal and alerts into the three files
listed above for audit convenience.

#### Current L1 market-structure snapshot

`bsp_events.market_structure_snapshot`,
`online_state.market_structure_snapshot`, and the separately exported JSON
share schema `chan_market_structure_snapshot_v1`.
Its classification contract is frozen by
`rules_revision=chan-l1-market-structure-lesson20-21-49-v1`; the online
observer rejects any other revision instead of silently reusing old state.

The only allowed inputs are the already validated official sidepath
`levels/centers_by_level`, the exact BSP event lanes produced from that
snapshot, and the latest row of the caller-supplied proven-closed K-line
prefix. No legacy BSP, external quote, inferred live bar, or MT5 execution
payload may be used as a fallback.

`snapshot_revision` is a semantic content identity. Volatile delivery
`manifest_revision` and `generation_revision` remain visible under `as_of` for
provenance but are excluded from this identity, so rebuilding identical
project data at the same closed bar is idempotent.

The reference center is the structurally latest confirmed formal L1 center:

- keep `LEFT_INSIDE_PARENT` and `PARENT_BOUNDARY_NO_LEAVE` only when
  `is_sure=true`;
- reject `LIVE_TAIL_OPEN`, `is_live_tail=true`, `parent_pending=true`,
  unconfirmed/missing members, future roots, invalid `ZD/ZG`, and a center
  ending after the closed-bar cutoff;
- `eligible_for_leave_based_bsp=false` does not remove a confirmed
  `PARENT_BOUNDARY_NO_LEAVE` from price-position analysis, but it sets
  `third_class_reference_eligible=false`;
- selection is deterministic by maximum
  `(end_seg_idx,start_seg_idx,center_id)`, never by input array order.

`price_position.code` has exactly three values:

```text
ABOVE_CENTER  <=> close > ZG
INSIDE_CENTER <=> ZD <= close <= ZG
BELOW_CENTER  <=> close < ZD
```

Boundary equality therefore remains inside the center. Third-point event state
is independent: a project 3B may use `pullback_low == ZG` and a project 3S may
use `pullback_high == ZD`, while the current close at either boundary is still
`INSIDE_CENTER`.

`third_point_status.third_buy/third_sell.project_state` is one of
`ABSENT`, `WATCH`, or `PROJECT_STRUCTURAL_CONFIRMED`. A prospective-tail row can
produce only `WATCH`. A confirmed state must be a formal/historical morphology
event tied to the selected center's stable content or hypothesis fingerprint
and must be bound to the exact current official snapshot: matching
`symbol/base_level`, `as_of.verified=true`, exact `root_l0_idx`, exact
`snapshot_revision`, and a present non-future event time are mandatory.
Missing causal fields fail closed. Rolling `center_id` is audit metadata, not
the binding key.

`chan_state.code` is the five-way Lesson 49 project classification:

```text
INSIDE_CENTER_EXTENSION
BELOW_CENTER_WITHOUT_THIRD_SELL
BELOW_CENTER_AFTER_THIRD_SELL
ABOVE_CENTER_WITHOUT_THIRD_BUY
ABOVE_CENTER_AFTER_THIRD_BUY
```

Opposite-direction historical evidence does not create a sixth state: an
above-center case reads 3B only, a below-center case reads 3S only, and an
inside-center case remains center extension. Both event histories remain
visible for audit.

Missing/invalid closed data, center identity, or center provenance yields
`unavailable` or `no_confirmed_center`; a consumed bad official prefix replaces
the previous value with `status=blocked` so stale structure is never presented
as current. Missing proven-closed rows or a changed structure revision at an
already-consumed bar invalidates the persisted snapshot without manufacturing
a later bar clock, cancels open continuity, and forces the next real prefix
through recovery warmup. The separate export accepts an online snapshot only
when its source structure revision equals the current BSP bundle revision.

The snapshot is always analysis-only:

```text
decision.entry_authorized = false
decision.ea_export_allowed = false
```

`PROJECT_STRUCTURAL_CONFIRMED` does not by itself claim original-text entity
equivalence. Unless the event explicitly carries a proven
`semantic_mapping`, `original_text_qualification` is
`UNPROVEN_ENGINEERING_MAPPING`. The current project execution policy remains
authoritative and fail-closed.

Every realtime signal records `anchor_time`, `first_seen_time`,
`evidence_complete_time`, `signal_time`, `decision_cutoff_time`,
`first_seen_generation`, `is_backfilled`, and structure/MACD/center/rules
revisions. `signal_time` must equal `decision_cutoff_time`.

`bsp_events.historical_morphology_events` contains target-level shape facts
that are already behind the current root cutoff. These rows use
`analysis_lane=historical_morphology`,
`analysis_state=MORPHOLOGY_CONFIRMED`, and
`interval_nesting.status=NOT_REQUIRED`. They never backfill a realtime trigger.
The lane covers first-, second-, and third-class morphology. A second-class
historical event may use a historical first-class shape as its anchor; a
current-growth second-class event requires either a persisted realtime
first-class anchor or a validated prior-prefix causal L0-turn anchor. The latter
is an engineering-only path and must expose
`anchor_kind=causal_l0_trend_turn_evidence`,
`schema_version=chan_bsp_realtime_l0_trend_turn_anchor_v1`,
`claims_lower_level_first_class=false`, and
`second_class_path=small_level_to_large_level_engineering_anchor`; its event
also contains `anchor_reference` and `evidence_semantics`, and it cannot be
backfilled into a live signal or first-class ledger. The observer reads only the
incoming/prior causal ledger; a candidate generated at the current cutoff is
appended after event detection and cannot feed that same prefix. If the official
L0 movement core is absent, the event is kept in `prewatch_tail_setups` with
`readiness.status=WAIT_L0_MOVEMENT_CORE`; once the core exists it moves to
`prospective_tail_setups` with the locator readiness reused. A same-level
validated realtime first anchor wins when both paths bind one tail.

`bsp_events.prewatch_tail_setups` contains revocable current tails for which
the accepted same-level classifier has not yet produced an official L0
movement center core inside the tail. A single L0 segment belongs here and is
not a public WATCH candidate.

`bsp_events.prospective_tail_setups` contains revocable
`chan_bsp_prospective_setup_v1` WATCH records with
`watch_stage_eligibility.status=READY`. They are derived only from the
official L0 classifier's suffix `boundary_pending`; each record has
`is_prospective=true`, `chan_movement_qualified=false`, `trigger.status=BLOCKED`,
and `delivery.status=BLOCKED`. A later formal event may continue the same
hypothesis and preserve `first_seen_time`, but the prospective record itself
can never enter `outbox`.

`bsp_events.macd_early_warning_observations` is an additive local-only lane of
revocable `chan_bsp_macd_early_warning_v1` records. It compares a prior
confirmed same-direction L0 A leg and the current active L0 C leg inside an
already-qualified prospective L1 hypothesis, using only closed-prefix MACD
`24/52/18`. A and C metrics must share one `macd_revision`; every observation
also binds the exact `snapshot_revision`, root cutoff, source hypothesis and
independent warning rules revision. Every row keeps `formal_bsp=false`,
`revocable=true`, `trigger.status=BLOCKED`, `delivery.status=BLOCKED`,
`execution_authorization.status=BLOCKED`, and
`execution_authorization.ea_export_allowed=false`. In second-/third-class
contexts this remains an L0 locator aid and cannot alter their formal
structural definitions. Warning rows never enter `current_decision`, formal
`outbox`, `realtime_first_class_anchor_ledger`, EA, or MT5.

Example warning row:

```json
{
  "schema_version": "chan_bsp_macd_early_warning_v1",
  "prediction_id": "macdpred_...",
  "prediction_revision": "sha256:...",
  "source_hypothesis_id": "setup_...",
  "display_code": "1B?",
  "bsp_code": "1B",
  "side": "buy",
  "target_level": "L1",
  "locator_level": "L0",
  "bsp_family": "first",
  "status": "READY",
  "revocable": true,
  "formal_bsp": false,
  "is_prospective": true,
  "research_layer": "macd_area_estimate",
  "can_enter_formal_state_machine": false,
  "can_seed_realtime_first_class_anchor_ledger": false,
  "marker_root_l0_idx": 123,
  "evidence": {
    "status": "READY",
    "formula": "2 * current_directional_area < reference_directional_area",
    "area_multiplier": 2.0,
    "reference_directional_area": 12.3,
    "current_directional_area": 5.1,
    "estimated_area_ratio": 0.829268292683,
    "current_peak_smaller_than_reference": true,
    "histogram_peak_rolled_over": true,
    "terminal_leg_state": "ACTIVE_CURRENT_PREFIX",
    "macd_parameter_contract": {
      "fast": 24,
      "slow": 52,
      "signal": 18,
      "source": "current_pipeline_default"
    },
    "macd_revision": "sha256:..."
  },
  "as_of": {
    "root_l0_idx": 123,
    "snapshot_revision": "sha256:...",
    "verified": true
  },
  "revisions": {
    "macd_early_warning_rules_revision": "chan-macd-area-times-two-early-warning-v1",
    "snapshot_revision": "sha256:...",
    "macd_revision": "sha256:..."
  },
  "trigger": {"status": "BLOCKED"},
  "delivery": {"status": "BLOCKED"},
  "execution_authorization": {
    "status": "BLOCKED",
    "local_audit_allowed": true,
    "ea_export_allowed": false
  }
}
```

`BACKFILLED_HISTORICAL_ANCHOR` rows are physically isolated from `outbox`.
The current `outbox` has `delivery_status=LOCAL_AUDIT_ONLY`; no MT5 or EA
consumer is allowed. BSP events also expose `semantic_mapping.status` and
must use `engineering_only` until original-text movement equivalence is
separately proved.

Each `prefix_observations.jsonl` row is one proven closed base-bar observation
and includes the five-field observation clock, `l0_revision`,
`official_structure_recomputed`, aggregate `observation_status/reason`, and
`formal_observation_status/reason`. `downstream_bundle_failures` is an array
of formal diagnostics containing `status`, `reason`, and, when present,
`input_validation`, `macd_diagnostics`, and prospective-tail diagnostics.
`status != ok` or `input_validation.passed != true` must be represented as a
blocked observation and must not enter the observer.

`online_state.blocked_observations` is an append-only causal barrier. Each row records the complete
clock, failure reason/details, cancelled open setup IDs, and `barrier_active`.
The next valid prefix clears the active barrier only through mandatory recovery
warmup; it cannot backfill an outbox signal or first-class ledger anchor across
the gap.

`prefix_replay_report.metadata` exposes
`runtime_state_checkpoint_every_prefixes` and
`runtime_state_persistence_mode`. Production/default mode is `every_prefix`.
An offline acceptance replay may declare
`periodic_checkpoint_plus_restart_and_final`; this changes crash durability
only, while every closed prefix is still observed and audited. The first,
configured restart, and terminal states remain mandatory persisted checkpoints.

Each completed formal event additionally exposes read-only official
movement-proxy evidence:

```json
{
  "semantic_mapping": {
    "status": "engineering_only",
    "claims_original_text_equivalence": false,
    "target_legs_all_official_proxy_qualified": false,
    "legs": [
      {
        "role": "first_return_leg",
        "chan_movement_qualified": false,
        "official_movement_proxy_qualified": false,
        "movement_proxy_qualification": {
          "schema_version": "chan_bsp_movement_proxy_qualification_v1",
          "rules_revision": "official-movement-proxy-v1",
          "status": "UNQUALIFIED",
          "proxy_type": "",
          "completeness": "",
          "target_level": "L1",
          "child_level": "L0",
          "direct_child_count": 3,
          "confirmed_child_center_count": 0,
          "leave_qualified_child_center_count": 0,
          "endpoint_audit_status": "short_walk_not_required",
          "endpoint_basis": "segment_high_low_range",
          "reasons": ["confirmed_child_center_missing"],
          "evidence_scope": "official_direct_child_structure_only",
          "claims_original_text_equivalence": false
        }
      }
    ]
  }
}
```

`QUALIFIED_PROXY` means only that the official direct-child scope is closed and
contains enough official center evidence to classify a `trend` or `range`
proxy. It does not set `chan_movement_qualified=true`, does not change formal
BSP validity, and cannot by itself enter `TRIGGERED`, `EMITTED`, MT5, or EA.

`realtime_first_class_anchor_ledger.json` contains only first-class events
that actually reached online `EMITTED` at a historical prefix. The offline
bundle builder never merges newly calculated current/final-snapshot
first-class events into it.
Each row is a `realtime_first_class_anchor_v1` envelope. Naked events,
backfilled rows, missing signal IDs, mismatched event revisions, or unequal
`signal_time`/`decision_cutoff_time` are rejected. The separate
`realtime_l0_trend_turn_anchor_ledger.json` contains only
`realtime_l0_trend_turn_anchor_v1` envelopes; these records have no signal ID,
`signal_time` is empty, `is_backfilled=false`, and carry structure/MACD/center/
event revisions. Both the envelope and its nested event carry an explicit
ACTIVE lifecycle (`state/status` on the envelope and `online_state=ACTIVE` on
the event); stable content fingerprints and root cutoffs must agree. They are
valid only when ACTIVE and only for the next prefix's small-to-large 2B/2S
path. Rebinding validates symbol/level, a unique stable source fingerprint, confirmed leg direction, and continued trend qualification; unrelated global revision changes and an historical locator no longer being the current tail do not by themselves invalidate the prior anchor.

`prefix_replay_report.json` records `causal_checks_run`,
`future_function_violations`, and `restart_idempotency_verified`. A completed
acceptance replay requires a positive causal-check count, zero violations, and
a successful persisted-state reconstruction.
Replay metadata also declares
`closure_proof=strictly_later_source_row_exists` and the count of excluded
unproven source-tail rows. It also records the frozen source SHA-256.
`prefix_review_snapshots.json` stores bounded L0/L1/center views captured at
first observation or a state transition; `online_manual_review.html` must draw
those prefix snapshots rather than substituting the final structure.

## Sync manifest

File: `<stub>_sync_manifest.json`.

This is the generation ledger: requested/actual ranges, update mode, segment counts, file paths, incremental details, continuity report, local BSP audit status, recovery info, MT5 copy warnings, and output revisions.

## MT5 center payloads

Files: `<stub>_L1_centers.json`, `<stub>_L2_centers.json`.

Shape:

```json
{
  "schema_version": "mt5_centers_v1",
  "revision": "sha256:<hash>",
  "generated_at": "YYYY.MM.DD HH:MM:SS",
  "symbol": "XAUUSD",
  "base_level": "KL_TYPE_K_1M",
  "level": "L1",
  "center_count": 0,
  "centers": [
    {
      "name": "L1C_1",
      "level": "L1",
      "center_idx": 1,
      "start_time": "YYYY.MM.DD HH:MM:SS",
      "end_time": "YYYY.MM.DD HH:MM:SS",
      "zd": 0.0,
      "zg": 0.0,
      "dd": 0.0,
      "gg": 0.0,
      "is_sure": true,
      "segment_count": 3,
      "parent_name": "seg12"
    }
  ]
}
```

Contract:
- MT5 indicators consume the top-level `centers` array only.
- `start_time`, `end_time`, `zd`, and `zg` are required for rectangle drawing.
- `<stub>_centers.json` remains a legacy/additive analysis artifact and is not the MT5 drawing contract.

## Optional v1 additions

Files: `<stub>_centers.json`, `<symbol>_stock_signals.json`.

These are additive outputs. Existing MT5 and stock consumers must not depend on them until their readers are explicitly updated.

## L0 to L4 side-path delivery

The authoritative V8 MT5 publication profile is flat and replaces the former
sidepath filename family. Legacy/shadow readers retain their separate
five-file compatibility profile.

- `<stub>_L0_sidepath.json` through `<stub>_L4_sidepath.json`
- `<stub>_L0_centers_sidepath.json` through `<stub>_L4_centers_sidepath.json`
- `<stub>_L0.json` through `<stub>_L4.json` (MT5 segment contract)
- `<stub>_L0_centers.json` through `<stub>_L4_centers.json`
- `<stub>_mt5_display.json` (`mt5_sidepath_display_v1`, recent-data combined display)
- `<stub>_generation.json` (`sidepath_mt5_generation_v1`, commit marker)
- `<stub>_L0_to_L4_sidepath_manifest.json`
- `<stub>_L0_to_L4_sidepath_provenance.json`
- `<stub>_L0_to_L4_sidepath_anomalies.json`
- `<stub>_L0_to_L4_sidepath_full.json`

Each level file uses `schema_version=same_level_sidepath_segments_v1` and contains a SHA-256 revision.
The manifest uses `schema_version=same_level_l0_to_l4_sidepath_manifest_v1`. Its quality gate must be
checked before promotion: `promotable_to_main_flow=false` whenever any recursive level still has an
unresolved fallback audit failure. Writes are atomic. The local audit files
keep the `_sidepath` suffix, but they are not a second MT5 authority.

Official centers are materialized only for L0-L3. A formal center is rescanned
inside exactly one final parent segment (L0→L1, L1→L2, L2→L3, L3→L4); it never
borrows a leave segment from the next parent. In addition, the current prefix's
single official suffix/both `boundary_pending` parent may be rescanned by the
same algorithm and exposed in the same `centers_by_level` source as a
watch-only live center. It is not materialized as a confirmed higher-level
segment. L4 center output remains an empty compatibility slot because L5 does
not exist.

Every L0-L3 center carries an explicit snapshot lifecycle:

- `LEFT_INSIDE_PARENT`: `leave_seg_idx` exists and belongs to the same
  **confirmed final** parent.
- `PARENT_BOUNDARY_NO_LEAVE`: the center ends at a parent boundary without an in-parent leave.
- `LIVE_TAIL_OPEN`: either the owner is the last final parent with explicit
  unfinished evidence, or the owner is the current official
  `boundary_pending` suffix parent. A pending-parent live center remains
  `LIVE_TAIL_OPEN` even when a current in-scope `leave_seg_idx` is visible,
  because the parent and its L1 boundaries can still be rewritten. This state
  may move or disappear on the next snapshot.

The booleans `has_in_parent_leave`, `is_live_tail`, and `eligible_for_leave_based_bsp` must agree with
that lifecycle. Missing `is_sure` is unknown and is never treated as evidence of a live tail. MT5 center
payloads repeat the lifecycle/evidence fields, and their `is_sure` value is no longer hard-coded true.
Pending-parent live rows additionally carry
`parent_pending=true`, `parent_pending_unit_id`,
`parent_pending_side`,
`parent_source_level_local_indices`,
`parent_source_root_l0_segment_indices`, and
`parent_scope_fingerprint`. They are always `is_sure=false` and
`eligible_for_leave_based_bsp=false`; formal first/second/third-class detectors
must reject them.

Additional runtime contracts:

- `contract_validation.schema_version=same_level_sidepath_contract_validation_v1`
- `<stub>_L0_to_L4_sidepath_progress.json`
- `<stub>_L0_to_L4_sidepath_error.json` on failure
- batch `sidepath_health.json` with `schema_version=same_level_sidepath_health_v1`
- prior metadata snapshots under `history/`; current valid files are preserved when a new run fails validation.

### BSP execution authorization contract

`chan_bsp_events_v1` is a structural and causal-audit envelope. During manual
acceptance it must expose:

```json
{
  "execution_policy": {
    "status": "BLOCKED",
    "human_acceptance_status": "PENDING",
    "semantic_equivalence_status": "UNPROVEN",
    "local_audit_allowed": true,
    "ea_export_allowed": false
  },
  "latest_triggered_event": null,
  "latest_local_audit_triggered_event": {}
}
```

A current-prefix project BSP may enter the local online journal with
`actionability.status=LOCAL_AUDIT_ONLY`,
`delivery.status=LOCAL_AUDIT_PENDING`, and
`execution_authorization.ea_export_allowed=false`. This preserves the
first-seen/evidence-complete/signal clocks needed for human review without
claiming an executable order.

The EA adapter fails closed unless all of the following are explicit:

- envelope `execution_policy.status=APPROVED`;
- `human_acceptance_status=APPROVED`;
- `semantic_equivalence_status=PROVEN`;
- event `execution_authorization.status=APPROVED`;
- event `semantic_mapping.claims_original_text_equivalence=true`;
- event is fresh, active, and targets L1.

Missing fields are denial, not backward-compatible approval.

`chan_bsp_macd_early_warning_v1` is permanently local-only. Even a `READY`
observation and `PREDICTION_VISIBLE` journal state remain blocked, cannot be auto-upgraded by downstream
defaults, and must never be treated as a formal outbox, ledger, EA, or MT5
payload.

### MACD PREWATCH warning contract

`chan_bsp_macd_prewatch_warning_v1` is a separate, weaker local-audit lane.
It is not a relaxed formal BSP and is not an alias of
`chan_bsp_macd_early_warning_v1`.

Required distinguishing fields:

```json
{
  "schema_version": "chan_bsp_macd_prewatch_warning_v1",
  "bsp_family": "third",
  "bsp_code": "3B",
  "side": "buy",
  "display_code": "3B~",
  "warning_stage": "PREWATCH",
  "warning_lane": "macd_prewatch",
  "formal_bsp": false,
  "research_layer": "macd_area_estimate_prewatch",
  "watch_stage_eligibility": {
    "status": "PREWATCH",
    "reason": "official_l0_movement_not_formed"
  },
  "actionability": {
    "status": "LOCAL_AUDIT_PREWATCH_WARNING"
  },
  "execution_authorization": {
    "status": "BLOCKED",
    "ea_export_allowed": false
  },
  "trigger": {"status": "BLOCKED"},
  "delivery": {"status": "BLOCKED"}
}
```

The official BSP bundle exposes additive fields
`macd_prewatch_warning_count`, `macd_prewatch_warning_observations`, and
`macd_prewatch_warning_diagnostics`. Offline replay writes separate
`macd_prewatch_state.json`, `macd_prewatch_journal.jsonl`, and
`macd_prewatch_alerts.jsonl` artifacts. None of these fields or files is an
execution interface.

The warning contract covers exactly six L1 codes. Their mapping is strict:
`first/buy/1B`, `first/sell/1S`, `second/buy/2B`, `second/sell/2S`,
`third/buy/3B`, and `third/sell/3S`. A mismatch is blocked before an
observation is materialized. Replay report summaries expose
`supported_bsp_codes`, `alert_counts_by_bsp_code`, and
`current_visible_counts_by_bsp_code` for both WATCH and PREWATCH lanes.

## Prefix replay scheduling fields (additive)

`prefix_observations` retain the existing fields and may additionally include:

```json
{
  "replay_mode": "causal-hybrid",
  "evaluation_path": "FULL|LIGHT|NON_CAUSAL",
  "evaluation_reason": "safe_idle_prefix",
  "causal_status": "CAUSAL|NON_CAUSAL",
  "scheduler_elapsed_ms": 0.0,
  "bundle_build_elapsed_ms": 0.0,
  "semantic_state_fingerprint": "sha256:..."
}
```

Online reports add `replay_mode`, `causal_status`, full/light/non-causal counts,
reason counts, and elapsed time by path. `final-segment` uses the independent
`chan_bsp_final_segment_audit_report_v1` schema and must not write online state,
outbox, or realtime anchor-ledger artifacts.

`semantic_state_fingerprint` is a normalized per-prefix equality witness over
the formal observer, WATCH/PREWATCH observers, their journals/outbox/anchor
ledger, current activity evidence, and all structure/event/snapshot/MACD/center
and rules revisions. It excludes only scheduling/performance fields; a
revision change is semantic evidence and must invalidate equality. The
official same-level manifest revision excludes `level_runs.timings_ms` and the
report/scheduler fields `elapsed_seconds`, `update_mode`,
`append_only_detected`, and `contract_validation`; those values remain in the
manifest/report payloads. Display revisions exclude wall-clock rendering
metadata while retaining it for display. It does not turn the hybrid path into
a second structural implementation. Reports also
carry `replay_entry_wall_time`, `prefix_replay_end_wall_time`,
`artifact_boundary_wall_time`, `prefix_replay_elapsed_ms`, and
`e2e_to_artifact_boundary_ms`. Full/light/non-causal counts are computed solely
from `prefix_observations`; a supplied metadata count mismatch is invalid.

## A-share production run contracts

- Calendar: `a_share_trading_calendar_v1`; `timezone` must be `Asia/Shanghai`; every day has `OPEN`, `CLOSED`, or `UNKNOWN`. Runtime never infers missing dates.
- Run manifest: `a_share_production_run_manifest_v3`; state is `STARTED`/`HEARTBEAT` then one terminal state (`SUCCEEDED`, `FAILED`, `ABANDONED`, `SKIPPED`). Writes are atomic.
- Report artifacts: six paths under `files` (`json`, `csv`, `html`, `summary`, `results`, `failures`) are required and SHA256-validated before publication.
- Delivery state: `telegram_delivery_state_v1`; each deterministic chunk is `PREPARED`, `IN_FLIGHT`, `SENT`, or `UNCERTAIN`. `IN_FLIGHT`/`UNCERTAIN` is not automatically resent.
- Causal boundary: `causal_observer_capability=disabled` and `current_second_class_publishable=false` are valid production values. Confirmed current 2B/2S may only come from the online orchestrator outbox after verified closed-prefix clocks; historical snapshot rows never satisfy this field.
