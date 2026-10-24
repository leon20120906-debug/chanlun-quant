from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from ..context import build_signal_context
from ..engine import run_realtime_signal_engine
from ..models import RealtimeSignal
from .feed import RealTimeDataFeed
from .push import ConsolePusher, DingTalkPusher, WeChatWorkPusher

_log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------


@dataclass
class RealTimeMonitorConfig:
    symbols: list[str] = field(default_factory=list)
    base_level: str = "1M"
    interval_seconds: int = 60
    min_klines: int = 100
    use_rust: bool = True
    dedup_window_seconds: int = 3600
    signal_rule_config: dict[str, Any] = field(default_factory=dict)
    wechat_webhook: str = ""
    dingtalk_webhook: str = ""
    dingtalk_secret: str = ""

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "RealTimeMonitorConfig":
        return cls(
            symbols=list(raw.get("symbols") or []),
            base_level=str(raw.get("base_level") or "1M"),
            interval_seconds=int(raw.get("interval_seconds") or 60),
            min_klines=int(raw.get("min_klines") or 100),
            use_rust=bool(raw.get("use_rust", True)),
            dedup_window_seconds=int(raw.get("dedup_window_seconds") or 3600),
            signal_rule_config=dict(raw.get("signal_rule_config") or {}),
            wechat_webhook=str(raw.get("wechat_webhook") or ""),
            dingtalk_webhook=str(raw.get("dingtalk_webhook") or ""),
            dingtalk_secret=str(raw.get("dingtalk_secret") or ""),
        )


# ---------------------------------------------------------------------------
# monitor
# ---------------------------------------------------------------------------


class RealTimeMonitor:
    """Continuous watch loop: fetch data → compute → detect → push.

    Usage::

        monitor = RealTimeMonitor(
            symbols=["000001", "000002"],
            config={"base_level": "1M", "interval_seconds": 60},
        )
        monitor.start()          # blocking
        # or
        monitor.run_once()       # single iteration (for cron / testing)
    """

    def __init__(
        self,
        symbols: list[str],
        config: Mapping[str, Any] | None = None,
    ) -> None:
        cfg = RealTimeMonitorConfig.from_mapping(config or {})
        cfg.symbols = [str(s).strip() for s in symbols if str(s).strip()]
        self._cfg = cfg
        self._feed = RealTimeDataFeed(symbols=cfg.symbols)
        self._seen_ids: set[str] = set()  # dedup within window
        self._seen_at: dict[str, float] = {}  # id → timestamp
        self.analysis_status: dict[str, dict[str, Any]] = {}

        # notification channels (all optional)
        self._console = ConsolePusher()
        self._wechat = WeChatWorkPusher(webhook_url=cfg.wechat_webhook)
        self._dingtalk = DingTalkPusher(
            webhook_url=cfg.dingtalk_webhook,
            secret=cfg.dingtalk_secret,
        )

    # ------------------------------------------------------------------
    # main loop
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Blocking infinite loop.  KeyboardInterrupt stops cleanly."""
        _log.info(
            "RealTimeMonitor started | symbols=%d interval=%ds base=%s",
            len(self._cfg.symbols),
            self._cfg.interval_seconds,
            self._cfg.base_level,
        )
        try:
            while True:
                started = time.monotonic()
                self.run_once()
                elapsed = time.monotonic() - started
                sleep_for = max(0.0, self._cfg.interval_seconds - elapsed)
                if sleep_for > 0:
                    time.sleep(sleep_for)
        except KeyboardInterrupt:
            _log.info("RealTimeMonitor stopped via KeyboardInterrupt")

    def run_once(self) -> list[RealtimeSignal]:
        """Execute one detection cycle and return newly detected signals."""
        # 1. prune stale dedup entries
        self._prune_dedup()

        # 2. fetch quotes (best-effort)
        quotes = self._feed.fetch_quotes()
        all_signals: list[RealtimeSignal] = []

        for symbol in self._cfg.symbols:
            try:
                # 3. fetch minute klines for this symbol
                klines = self._feed.fetch_minute_klines(symbol, period="1")
                if len(klines) < self._cfg.min_klines:
                    _log.debug(
                        "%s: only %d klines (min=%d) – skipping",
                        symbol,
                        len(klines),
                        self._cfg.min_klines,
                    )
                    continue

                # 4. run the existing signal engine
                signals = self._run_signal_engine(symbol, klines)
                all_signals.extend(signals)
            except Exception:
                _log.warning("run_once failed for %s", symbol, exc_info=True)
                continue

        # 5. dedup & push
        new_signals = self._filter_new(all_signals)
        if new_signals:
            self._push_all(new_signals)
        return new_signals

    def _run_signal_engine(
        self, symbol: str, klines: list[dict[str, Any]]
    ) -> list[RealtimeSignal]:
        """Build validated official layers before running the three-level signal chain."""
        from chan_recursive_engine.api import compute_level0_from_klines
        from chan_recursive_engine.production_api import (
            build_official_sidepath_snapshot, validate_l0_to_l4_sidepath_bundle,
        )

        level0 = compute_level0_from_klines(
            symbol=symbol,
            base_level=self._cfg.base_level,
            klines=klines,
            config=self._cfg.signal_rule_config,
            use_rust=self._cfg.use_rust,
        )

        payload = level0.data.to_dict()
        bundle = build_official_sidepath_snapshot(
            list(payload.get("segments") or []), symbol=symbol, base_level=self._cfg.base_level,
        )
        validation = validate_l0_to_l4_sidepath_bundle(bundle)
        if not validation.get("passed"):
            self.analysis_status[symbol] = {"status": "invalid_structure", "validation": validation}
            raise ValueError("realtime_official_structure_contract_failed")
        layers = {level: list(bundle["levels"].get(level, {}).get("segments") or [])
                  for level in ("L0", "L1", "L2")}
        missing = [level for level in ("L1", "L2") if not layers[level]]
        if missing:
            self.analysis_status[symbol] = {"status": "insufficient_structure", "missing_levels": missing}
            _log.info("%s: waiting for official structure in %s", symbol, ", ".join(missing))
            return []

        result = run_realtime_signal_engine(
            symbol=symbol,
            base_level=self._cfg.base_level,
            layers=layers,
            zs_by_level={level: list(bundle["centers_by_level"].get(level) or []) for level in layers},
            klines=klines,
            config=self._cfg.signal_rule_config,
        )

        self.analysis_status[symbol] = {"status": "analyzed",
                                        "context_counts": result.get("context_counts", {}),
                                        "decision_chain": result.get("decision_chain", {})}
        raw_signals = list(result.get("signals") or [])
        return [
            RealtimeSignal.from_mapping(s, fallback_idx=idx).normalized(idx=idx)
            for idx, s in enumerate(raw_signals)
        ]

    # ------------------------------------------------------------------
    # dedup
    # ------------------------------------------------------------------

    def _filter_new(self, signals: list[RealtimeSignal]) -> list[RealtimeSignal]:
        now = time.time()
        new: list[RealtimeSignal] = []
        for signal in signals:
            key = self._dedup_key(signal)
            if key in self._seen_ids:
                continue
            self._seen_ids.add(key)
            self._seen_at[key] = now
            new.append(signal)
        return new

    def _dedup_key(self, signal: RealtimeSignal) -> str:
        """Unique key for dedup within window."""
        return f"{signal.symbol}|{signal.level}|{signal.side}|{signal.type}|{signal.anchor_segment_idx}"

    def _prune_dedup(self) -> None:
        cutoff = time.time() - self._cfg.dedup_window_seconds
        stale = [key for key, ts in self._seen_at.items() if ts < cutoff]
        for key in stale:
            self._seen_ids.discard(key)
            self._seen_at.pop(key, None)

    # ------------------------------------------------------------------
    # push
    # ------------------------------------------------------------------

    def _push_all(self, signals: list[RealtimeSignal]) -> None:
        """Push to all available notification channels."""
        # console always fires
        self._console.send_batch(signals)

        # optional channels
        if self._wechat.available:
            try:
                self._wechat.send_batch(signals)
            except Exception:
                _log.warning("WeChatWork push failed", exc_info=True)

        if self._dingtalk.available:
            try:
                self._dingtalk.send_batch(signals)
            except Exception:
                _log.warning("DingTalk push failed", exc_info=True)
