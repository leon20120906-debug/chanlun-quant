# Official BSP architecture

## Status

The production analysis path is the new `chan_bsp` event system over the validated official same-level L0-L4 bundle.
The historical `chan_bsp.live` pipeline and its `mt5_bsp_live_v1` payload are retired. MT5 currently receives only official L0-L4 structure/display files; BSP and EA signal publication to MT5 stays disconnected until the new event contract is manually accepted.

## Single structure source

```text
official same-level delivery
-> validate_l0_to_l4_sidepath_bundle (fail closed)
-> levels[L0..L4] + centers_by_level + provenance + revisions
-> L1-only chan_bsp structural detectors
-> L1 -> L0 interval nesting through exact direct-child provenance
-> critical-L1-internal L0 divergence confirmation
-> L2 center-defined regime + segment-defined phase
-> L3/L4 strategic risk context
-> independent MACD area×2 warning lane over the active C leg (local-only, revocable, closed-prefix only)
-> local bsp_events audit payload
```

BSP code must not rebuild L0-L4, centers, or parent-child relations. A direct caller of `build_official_bsp_event_bundle` must provide a passed `contract_validation` whose `bundle_revision` exactly matches the current bundle; absence, failure, or a stale/mismatched validation returns `status=unavailable`.

## Modules

- `src/chan_bsp/first_class.py`: standard trend-divergence 1B/1S; requires at least two same-direction non-overlapping official centers, new whole-leg extreme and bound MACD strength divergence.
- `src/chan_bsp/second_class.py`: first completed target-level return after a confirmed same-level first-class anchor. The return may finish above, equal to, or below the first-buy extreme (mirrored for sells); that relation changes quality/risk, not structural validity.
- `src/chan_bsp/third_class.py`: completed departure and first return relative to the nearest official center; boundary touch is accepted, center re-entry is rejected.
- `src/chan_bsp/interval_nesting.py`: recursively follows the terminal direct child from target level to L0 using official provenance only.
- `src/chan_bsp/promoter.py`: at every parent→child step, requires the terminal child leg to diverge from the preceding same-direction child leg with revision-bound MACD evidence. For the production L1 target, all L0 evidence must remain inside the critical L1 provenance; no later reversal is required.
- `src/chan_bsp/l2_context.py`: classifies the L2 regime from confirmed same-parent official centers. A center is usable only when all official member segments are confirmed at the cutoff. The containing L2 segment direction is emitted separately as the current phase and never substitutes for the center-defined regime.
- `src/chan_bsp/triggering.py`: creates a current trade trigger only when the internal L0 divergence evidence completes at the current snapshot tail. Historical confirmations remain anchor-only, so they can support later second-class detection without being republished as fresh trades.
- `src/chan_bsp/bundle.py`: L1-only trade-target orchestration, diagnostics, freshness and local audit bundle. Direct L2/L3 detector calls remain test/research capabilities but are not production trade targets.
- `src/chan_bsp/semantics.py`: prevents official engineering segments and L0
  positioning evidence from being mislabeled as already-proved original-text
  complete movements.
- `src/chan_bsp/online/`: closed-bar clock, stable identities, per-family
  observers, append-only journal, realtime first-class anchor ledger, restart
  idempotency, backfill isolation, and local-audit outbox.
- `chan_bsp.online.macd_early_warning` plus
  `chan_bsp.online.macd_early_warning_observer`: compares a
  prior A leg with the current active C leg under the same provenance/revision
  using closed-prefix MACD `24/52/18`, emits revocable local-only `1B? / 1S?`
  warnings, and in second-/third-class contexts serves only as an L0 locator
  aid. It never rewrites structural definitions or enters formal
  outbox/ledger/EA publication.

The normative rule matrix and original-text references are in `docs/BSP_INTERVAL_NESTING_RULES.md` at repository root.

## L1 trading model and higher-level responsibility

The production trade model is fixed:

```text
L1 defines 1/2/3 class BSP
-> L0 confirms divergence inside that terminal L1 leg
-> L2 defines regime from centers and phase from its current segment
-> L3/L4 command strategic risk size
```

The independent `macd_early_warning` lane is outside that production model. It
may label revocable `1B?/1S?/2B?/2S?/3B?/3S?` style warnings before a formal
point exists, and inside second-/third-class contexts it only helps L0 tail
positioning; it never changes the structural definition of formal 1/2/3 class
BSP.

L2/L3/L4 never rewrite whether an L1 1/2/3 class point exists. They command risk size after structural and interval-nesting confirmation:

- L4 aligned/opposed: `+15/-15` score.
- L3 aligned/opposed: `+10/-10` score.
- L2 center-defined trend aligned/opposed: `+15/-15` score.
- L2 aligned pullback/rebound phase: additional `+5`; an advancing segment does not redefine the trend and receives no phase bonus.
- L2 consolidation or unconfirmed regime: neutral. A bare L2 segment direction is never promoted to `UP_TREND` or `DOWN_TREND`.
- A second-class return that does not hold the first-class extreme: `-10` quality adjustment, while the 2B/2S remains valid.

The score maps to A/B/C grades and `1.0/0.5/0.25` risk multipliers. Missing higher-level context is neutral; it is never silently interpreted as alignment or opposition. The EA adapter rejects any event whose `target_level` is not `L1`.

## State and time contract

```text
STRUCTURAL_CANDIDATE
-> NESTING_CONFIRMED
-> TRIGGERED
-> (future delivery after manual acceptance)
```

`detected_at` is the completion time of the terminal L0 divergence leg inside the critical L1 segment. `evidence_complete_at_root_l0_idx` records that internal terminal root. In a current-live snapshot, only a confirmation whose internal divergence evidence completes at the current cutoff can become `TRIGGERED`; older confirmations are `HISTORICAL_ANCHOR_ONLY`.

The independent warning lane keeps a separate revocable clock:

```text
observation.status = READY
-> PREDICTION_VISIBLE
-> PREDICTION_REVOKED | PREDICTION_EXPIRED
```

`READY/PREDICTION_VISIBLE` means only that the active C leg satisfies the
area×2 warning rule on the current closed prefix. A warning already present at
the replay warmup boundary is marked backfilled and never alerted. The lane is
always `formal_bsp=false`, never
becomes a formal trigger, never enters the first-class ledger or formal
outbox, and never reaches EA/MT5 publication.

Second-class detection consumes `first_class_anchor_ledger`. An entry enters that ledger only when it was actually confirmed at a prior/current snapshot tail with a valid event revision. A first-class point inferred retrospectively from the latest full snapshot is not allowed to anchor a second-class point. Ledger anchors are relocated by stable L0-content fingerprint, not rolling-window root numbers.

Historical backtests must use the strict per-prefix official rebuild as the
golden baseline. Looking up roots in a final full snapshot cannot prove that
the higher-level structure was known at that historical time. The additive
causal-hybrid scheduler may cache an unchanged official bundle only after a
successful `FULL` evaluation; it still records one observation per closed bar.

The local replay entry point is
`scripts/replay_bsp_online_prefixes.py`. It invokes the official L0 generator
and official L0-L4 bundle once for every selected closed base bar in strict
mode (and on every hybrid barrier), then feeds only that prefix's event bundle
to `OnlineBspOrchestrator`. Its outbox is for
manual acceptance only and is not an execution interface. The additive
`macd_early_warning` lane is rebuilt from the same closed prefix only, binds
its A/C comparison to one `macd_revision`, the exact `snapshot_revision`,
source hypothesis and root cutoff, and remains local-audit-only even when it
reaches `READY/PREDICTION_VISIBLE`.

The replay may cache an unchanged official structural bundle. In strict mode,
and whenever the hybrid scheduler sees a structural/ledger/recovery barrier,
it rebuilds the formal BSP/MACD evidence for the current kline prefix. Hybrid
`LIGHT` is allowed only when the last successful `FULL` bundle proved empty
events, tail setups, WATCH/PREWATCH observations, and pending diagnostics; any
such activity keeps the next prefix on `FULL`. It may compute the deterministic
MACD series once for a frozen input and pass only an exact,
timestamp/close-validated prefix slice to the current observation. Extra future
rows, missing rows, or misaligned rows are rejected; the per-observation MACD
revision is calculated from that prefix slice only. The formal builder consumes
that validated slice so its evidence cannot silently use a different cutoff.

The replay cache key and cached official payload are updated atomically for
every observed L0 revision, including revisions whose official contract fails.
This prevents an invalid payload from replacing the in-memory bundle while an
earlier successful revision remains as the cache key. A non-`ok` formal
downstream bundle is recorded as a causal barrier before
the observer is called. If the terminal prefix is blocked, final reconciliation
stops at that barrier and never reuses a stale pre-gap event bundle.

Live and periodic operation persists every closed-prefix state. The offline
acceptance replay may explicitly checkpoint runtime state every N prefixes to
avoid repeatedly rewriting a growing multi-megabyte audit journal; observation
and decisions still run on every prefix, and the first, restart, and terminal
states are always persisted. The replay report discloses the cadence and mode.
Atomic checkpoint replacement uses bounded exponential-backoff retries for
transient Windows `PermissionError` sharing violations and otherwise fails
closed.

The pure terminal-domain structural solver may be memoized across adjacent
prefixes only by a complete geometry key: every segment index, endpoint, raw
high/low, normalized direction, and all solver-profile parameters.  A changed
geometry/profile is a cache miss.  Cache reuse must preserve byte-equivalent
official levels, centers, revisions, and MT5 payloads; it never authorizes
tail-only bundle reuse or rolling-center identity.

Second-class anchors come only from the persisted online
first-class ledger; same-snapshot first-class events are not ledger proof.
The prospective second-class observer owns only the active-return WATCH and
revocable L0 positioning lane.  A first return that becomes a confirmed
official L1 in the current prefix is detected by `second_class.py` during the
same `bundle.py` build; consumers must not invoke the prospective observer
alone and treat it as the complete formal second-class detector.
Production **formal** first-class grouping fails closed without stable
final-parent root provenance.  The isolated first-class prospective observer
may additionally bind an official boundary-pending parent by its revalidated
content fingerprint and emit `WATCH_ONLY`; because every center in that
provisional parent is revocable, this lane is always `formal_bsp=false`,
`trigger=BLOCKED`, and cannot seed the realtime first-class ledger.  First- and
second-class prospective observers may expose a current active-tail strict L0
divergence as `PROVISIONAL_L0_READY`, mirroring the existing third-class
positioning lane; this remains revocable engineering evidence and never enters
the formal READY/outbox path. Acceptance
reconstructs the observer from its persisted state mid-replay and reports
explicit causal-check and future-violation counts.
Second-class input requires the full persisted realtime-ledger envelope, not a
naked first-class event. Third-class online setup identity contains level,
final-parent fingerprint, center core roots, ZD, and ZG. The replay excludes
the frozen input's last row unless another later row proves it closed.

## MT5 boundary

Current publication intentionally excludes:

- `*_bsp_live.json`
- `*_ea_signal.json`
- any BSP/EA payload in the MT5 output directory

The local official output may contain `*_bsp_events.json` for human review. Reconnecting MT5 must be a separate change after the new BSP rules, real-data golden cases, and manual audit have passed.

## Two-stage MACD warning sidecar

The local MACD area-times-two sidecar has two independent lanes:

```text
raw prospective L1 hypothesis
  -> PREWATCH (~): official L0 movement not formed
  -> WATCH (?):    official L0 movement gate passed
  -> formal BSP:   separate structural/nesting confirmation only
```

`PREWATCH` consumes only events whose watch eligibility is exactly
`PREWATCH/official_l0_movement_not_formed`. It reuses the same causal MACD
estimator as `WATCH`; no estimator hard gate is relaxed. The two lanes share a
stable source hypothesis but use separate prediction/alert namespaces,
observers, persistent state files, replay audits, and HTML marker classes.
Graduation to `WATCH` revokes the matching PREWATCH episode with
`graduated_to_watch_stage`.

Both lanes remain local audit evidence. They cannot enter the formal observer,
first-class anchor ledger, formal outbox, EA payload, MT5 payload, or change the
definition of a formal first/second/third-class point.

The shared sidecar accepts exactly this family contract:

```text
first:  1B / 1S   (terminal trend leg)
second: 2B / 2S   (first return after a realtime formal first-class anchor)
third:  3B / 3S   (first return outside the frozen center boundary)
```

The estimator is shared; the structural hypothesis is not. Builder and
observer both reject a family/side/code mismatch, and replay summaries report
all six codes separately.
## Causal hybrid prefix replay

`chan_bsp.online.replay_scheduler.ReplayScheduler` is a pure scheduling layer;
it does not rebuild structure or alter the formal BSP observers. `strict-bar`
is the golden reference. `causal-hybrid` may use `LIGHT` only when the last
validated official L0-L4 bundle is unchanged, no candidate/recovery barrier is
active, and the last successful `FULL` bundle explicitly proved empty events,
tail setups, WATCH/PREWATCH observations, and pending diagnostics; all
uncertainty routes to `FULL`. `final-segment` is explicitly `NON_CAUSAL` and
has a separate artifact schema with no online state.

Cross-cold-start official manifest/generation revisions are semantic equality
keys. Their producer keeps structure revisions stable by excluding
`level_runs.timings_ms` and the report/scheduler fields `elapsed_seconds`,
`update_mode`, `append_only_detected`, and `contract_validation` from the
manifest hash; those fields remain in the display/report payloads. Wall-clock
display metadata is likewise excluded from display hashes while retained for
rendering. A revision change is therefore a real invalidation signal, not a
scheduling hint; only scheduler and performance annotations are omitted from
`semantic_state_fingerprint`.
