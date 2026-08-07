# BSP online prefix acceptance — 2026-07-23

## Result

Engineering verification passed. Human semantic acceptance is **pending**.
Nothing in this report is an EA/trading instruction.

The current implementation must remain labelled `engineering_only`: the
repository still does not prove that one official L0/L1 segment is equivalent
to one complete lower-level movement type in the original-text sense.

## Rule and implementation audit

- Official `levels` and `centers_by_level` remain the only structure source.
- Production BSP target is L1; L0 is a locator, L2 is context, and L3/L4 only
  affect risk. L4 centers are not calculated.
- Formal first-class grouping fails closed without stable final-parent root
  provenance. Rolling `parent_trend_id` is not a production identity.
- Third-class detection accepts only `LEFT_INSIDE_PARENT` and uses the current
  project mapping `departure=center.end_seg_idx`,
  `return=center.leave_seg_idx`.
- Second-class detection consumes only a persisted realtime first-class
  ledger; same-snapshot/final-snapshot first-class events cannot seed it.
- The online observer separates `BACKFILLED_HISTORICAL_ANCHOR` from the local
  audit outbox and persists stable hypothesis/signal identities.
- Every closed bar rebuilds BSP/MACD evidence even when the official L0
  structural revision is unchanged.

## Deterministic acceptance

Detector-generated deterministic fixtures cover `1B`, `1S`, `2B`, `2S`,
`3B`, and `3S`:

- `output/bsp_online_acceptance_20260723/six_class_bsp_events.json`
- `output/bsp_online_acceptance_20260723/six_class_online_state.json`

These files are rule fixtures, not observed market signals.

## Real continuous prefix replay

Source:

`D:/trading/chan.py_ver8/rust_core/artifacts/mt5_sync/XAUUSD_KL_TYPE_K_1M/XAUUSD_KL_TYPE_K_1M_combined_klines.json`

Frozen input at load: 551,905 XAUUSD 1M rows. The unproven final source row
was excluded; all accepted rows have a strictly later source row proving the
interval closed. Replay used a 20,000-bar warmup plus 10 newly closed-bar
prefixes, producing 11 observations from 2026-07-23 11:49:00 through
11:59:00.

Observed result:

- 33 explicit cutoff/provenance causal checks;
- 0 detected future-function violations;
- persisted observer reconstruction at incremental bar 5 passed;
- 0 realtime outbox signals in this short window;
- one old `3S` (structure time `2026-07-13 14:35:00`) was isolated as
  `BACKFILLED_HISTORICAL_ANCHOR`;
- that historical point has no `signal_time` and was not emitted.

Artifacts:

- `output/xauusd_online_prefix_replay_20260723/prefix_replay_report.json`
- `output/xauusd_online_prefix_replay_20260723/prefix_observations.jsonl`
- `output/xauusd_online_prefix_replay_20260723/signal_journal.jsonl`
- `output/xauusd_online_prefix_replay_20260723/outbox.jsonl`
- `output/xauusd_online_prefix_replay_20260723/historical_annotations.json`
- `output/xauusd_online_prefix_replay_20260723/realtime_first_class_anchor_ledger.json`
- `output/xauusd_online_prefix_replay_20260723/online_manual_review.html`

## Human acceptance procedure

1. Open `online_manual_review.html`.
2. For every machine row choose: match, false positive, future function, or
   wrong time.
3. Enter every manually identified missed point in the missed-event box.
4. Export the review JSON.
5. Run:

   `python scripts/analyze_bsp_online_manual_review.py <exported-review.json> --output <analysis.json>`

The analyzer fails closed if any machine row lacks a verdict. Precision,
recall, false positives, false negatives, future-function labels, wrong-time
labels, and latency are not valid until that human review is completed.

## Verification commands

- BSP/online/rule tests: 95 passed.
- Higher-level/MT5 sidepath/config tests: 25 passed.
- Same-level center lifecycle/nesting contract tests: 8 passed.
- Existing MT5 JSON consumer validation for XAUUSD: `CONTRACT_OK`.
- Current HTML was rendered headlessly and inspected at
  `output/playwright/online_manual_review_current.png`.

No MQL/EA code was added or connected by this online BSP change. Existing
external periodic ver6 publication is outside this ver7 acceptance run.
