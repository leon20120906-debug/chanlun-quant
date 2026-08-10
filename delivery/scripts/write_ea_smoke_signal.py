from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
RUST_SRC = ROOT.parent / "rust_core" / "src"
if str(RUST_SRC) not in sys.path:
    sys.path.insert(0, str(RUST_SRC))

from mt5_sync_support.io import resolve_mt5_files_dir  # noqa:E402
from mt5_sync_support.naming import build_symbol_level_stub  # noqa:E402


def _load_config(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"config must be a JSON object: {path}")
    return payload


def _decimal_from_text(value: str, *, name: str) -> Decimal:
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise argparse.ArgumentTypeError(f"{name} must be decimal: {value}") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError(f"{name} must be > 0: {value}")
    return parsed


def _infer_point(entry_price_text: str) -> Decimal:
    text = str(entry_price_text).strip()
    if "." not in text:
        return Decimal("0.01")
    decimals = len(text.split(".", maxsplit=1)[1])
    if decimals <= 0:
        return Decimal("0.01")
    return Decimal(1).scaleb(-decimals)


def _as_json_number(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.00000001")))


def _build_signal_id(*, symbol: str, base_level: str, side: str, setup_type: str, anchor_dt: datetime) -> str:
    raw = f"SMOKE_{symbol}_{base_level}_{side}_{setup_type}_{anchor_dt.strftime('%Y%m%d_%H%M%S')}"
    for old, new in ((" ", "_"), (":", ""), (".", ""), ("-", ""), ("/", ""), ("\\", "")):
        raw = raw.replace(old, new)
    return raw


def build_smoke_payload(
    *,
    symbol: str,
    base_level: str,
    side: str,
    entry_price: Decimal,
    risk_points: Decimal,
    point: Decimal,
    setup_type: str = "ea_smoke_test",
    expire_minutes: int = 30,
    now: datetime | None = None,
) -> dict[str, Any]:
    anchor_dt = now or datetime.now()
    side_text = str(side).strip().lower()
    if side_text not in {"buy", "sell"}:
        raise ValueError(f"side must be buy or sell: {side}")
    risk_price = risk_points * point
    if risk_price <= 0:
        raise ValueError("risk_price must be > 0")

    if side_text == "buy":
        stop_loss = entry_price - risk_price
        take_profit_1 = entry_price + risk_price
        take_profit_2 = entry_price + risk_price * Decimal(2)
    else:
        stop_loss = entry_price + risk_price
        take_profit_1 = entry_price - risk_price
        take_profit_2 = entry_price - risk_price * Decimal(2)

    anchor_time = anchor_dt.strftime("%Y.%m.%d %H:%M:%S")
    signal_id = _build_signal_id(
        symbol=symbol,
        base_level=base_level,
        side=side_text,
        setup_type=setup_type,
        anchor_dt=anchor_dt,
    )
    signal = {
        "id": signal_id,
        "signal_id": signal_id,
        "symbol": symbol,
        "base_level": base_level,
        "side": side_text,
        "action": "enter",
        "setup_type": setup_type,
        "anchor_time": anchor_time,
        "anchor_price": _as_json_number(entry_price),
        "anchor_l0_segment_idx": 0,
        "entry_price": _as_json_number(entry_price),
        "stop_loss": _as_json_number(stop_loss),
        "take_profit_1": _as_json_number(take_profit_1),
        "take_profit_2": _as_json_number(take_profit_2),
        "risk_price": _as_json_number(risk_price),
        "risk_model": "manual_ea_smoke_signal",
        "quality_multiplier": 0.5,
        "expire_minutes": int(expire_minutes),
        "internal_probe_ready": False,
        "internal_end_ready": False,
        "source_event": {
            "event_type": setup_type,
            "entry_action": "enter",
            "event_time": anchor_time,
            "event_price": _as_json_number(entry_price),
            "smoke_test": True,
        },
    }
    return {
        "schema_version": "mt5_ea_signal_v1",
        "status": "ok",
        "symbol": symbol,
        "base_level": base_level,
        "source": "write_ea_smoke_signal",
        "generated_at": anchor_time,
        "smoke_test": True,
        "signal": signal,
    }


def _resolve_target_dir(config_path: Path, mt5_files_dir: str) -> Path:
    if mt5_files_dir.strip():
        return resolve_mt5_files_dir(mt5_files_dir)
    config = _load_config(config_path)
    return resolve_mt5_files_dir(config.get("mt5_files_dir"))


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(path)


def _backup_existing(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = ROOT / "artifacts" / "ea_smoke_backups" / stamp
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / path.name
    shutil.copy2(path, backup_path)
    return backup_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write a manual mt5_ea_signal_v1 smoke-test signal for ChanAutoTraderEA.")
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "mt5_sync.local.json")
    parser.add_argument("--mt5-files-dir", type=str, default="", help="override config mt5_files_dir")
    parser.add_argument("--symbol", type=str, default="XAUUSD")
    parser.add_argument("--base-level", type=str, default="1M")
    parser.add_argument("--side", choices=("buy", "sell"), default="buy")
    parser.add_argument("--entry-price", required=True, help="entry price used by the EA smoke signal")
    parser.add_argument("--risk-points", required=True, help="risk distance in MT5 points")
    parser.add_argument("--point", default="", help="point size; default inferred from entry-price decimals")
    parser.add_argument("--expire-minutes", type=int, default=30)
    parser.add_argument("--setup-type", type=str, default="ea_smoke_test")
    parser.add_argument("--dry-run", action="store_true", help="print the payload target without writing")
    parser.add_argument(
        "--confirm-ea-dry-run",
        action="store_true",
        help="required for writing a valid enter signal; verify ChanAutoTraderEA AllowLiveTrading=false first",
    )
    args = parser.parse_args(argv)

    entry_price = _decimal_from_text(args.entry_price, name="entry-price")
    risk_points = _decimal_from_text(args.risk_points, name="risk-points")
    point = _decimal_from_text(args.point, name="point") if str(args.point).strip() else _infer_point(args.entry_price)
    if args.expire_minutes <= 0:
        raise SystemExit("--expire-minutes must be > 0")
    if not args.dry_run and not args.confirm_ea_dry_run:
        raise SystemExit("refusing to write a valid enter signal without --confirm-ea-dry-run")

    mt5_files_dir = _resolve_target_dir(args.config, args.mt5_files_dir)
    stub = build_symbol_level_stub(args.symbol, args.base_level)
    target_path = mt5_files_dir / f"{stub}_ea_signal.json"
    payload = build_smoke_payload(
        symbol=args.symbol,
        base_level=args.base_level,
        side=args.side,
        entry_price=entry_price,
        risk_points=risk_points,
        point=point,
        setup_type=args.setup_type,
        expire_minutes=args.expire_minutes,
    )
    signal = dict(payload["signal"])

    backup_path = None
    if not args.dry_run:
        backup_path = _backup_existing(target_path)
        _write_json_atomic(target_path, payload)

    print(f"target_file={target_path}")
    if backup_path is not None:
        print(f"backup_file={backup_path}")
    print(f"signal_id={signal['signal_id']}")
    print(f"anchor_time={signal['anchor_time']}")
    print(f"side={signal['side']}")
    print(f"entry_price={signal['entry_price']}")
    print(f"stop_loss={signal['stop_loss']}")
    print(f"take_profit_1={signal['take_profit_1']}")
    print(f"take_profit_2={signal['take_profit_2']}")
    print(f"point={point}")
    print("ea_params=AllowLiveTrading=false; SignalFileName={SYMBOL}_KL_TYPE_K_1M_ea_signal.json; PollSeconds=5")
    print("warning=do not run this against a chart with AllowLiveTrading=true")
    print(f"written={not args.dry_run}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
