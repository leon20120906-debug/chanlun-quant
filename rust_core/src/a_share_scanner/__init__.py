"""A-share imports. Keep retired analysis and delivery out of current scans."""

from importlib import import_module

_EXPORTS = {
    "OFFICIAL_ENGINE": ".scanner",
    "OfficialAnalysisError": ".scanner",
    "TransientFetchError": ".scanner",
    "analyze_official_snapshot": ".scanner",
    "extract_daily_candidates": ".scanner",
    "validate_current_second_class_causal_outbox": ".scanner",
    "run_daily_scan": ".scanner",
    "scan_symbol": ".scanner",
    "write_daily_reports": ".report",
    "CausalGate": ".causal",
    "CausalObserver": ".causal",
    "daily_snapshot_causal_gate": ".causal",
    "RunLock": ".production_runtime",
    "RunManifestStore": ".production_runtime",
    "TradingCalendar": ".production_runtime",
    "DeliveryState": ".telegram_delivery",
    "TelegramDelivery": ".telegram_delivery",
    "TelegramDeliveryStore": ".telegram_delivery",
    "HistoricalLedger": ".historical_ledger",
    "HistoricalLedgerStore": ".historical_ledger",
    "HistoricalLedgerError": ".historical_ledger",
    "HistoricalRuleMismatch": ".historical_ledger",
    "HISTORICAL_LEDGER_SCHEMA_VERSION": ".historical_ledger",
    "HISTORICAL_CLAIM_REVISION": ".historical_ledger",
    "LedgerBootstrapRequired": ".historical_ledger",
    "LedgerGenerationMismatch": ".historical_ledger",
    "LedgerCoverageError": ".historical_ledger",
    "LedgerTerminalStateError": ".historical_ledger",
    "LedgerCollisionError": ".historical_ledger",
    "LedgerIntegrityError": ".historical_ledger",
    "historical_rules_fingerprint": ".historical_ledger",
    "validate_historical_observation": ".historical_ledger",
    "historical_claim_projection": ".historical_ledger",
    "historical_claim_revision": ".historical_ledger",
    "load_ledger_snapshot": ".historical_ledger",
    "build_historical_ledger_payload": ".historical_ledger",
    "build_ledger_proposal": ".historical_ledger",
    "validate_ledger_proposal": ".historical_ledger",
    "commit_succeeded_proposal": ".historical_ledger",
    "recover_succeeded_proposals": ".historical_ledger",
}

__all__ = list(_EXPORTS)


def __getattr__(name: str):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(name)
    value = getattr(import_module(module, __name__), name)
    globals()[name] = value
    return value
