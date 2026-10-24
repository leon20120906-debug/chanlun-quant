from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from .telegram import TelegramClient, load_telegram_config

DEFAULT_MAX_ENTER_SIGNAL_AGE_MINUTES = 30
DEFAULT_MAX_PREPARE_SIGNAL_AGE_MINUTES = 60
DEFAULT_ENTER_REPEAT_COOLDOWN_MINUTES = 240
DEFAULT_PREPARE_REPEAT_COOLDOWN_MINUTES = 240
DEFAULT_MAX_MARKET_CLOCK_GAP_MINUTES = 720


@dataclass(frozen=True)
class MT5SignalPushItem:
    symbol: str
    base_level: str
    side: str
    action: str
    setup_type: str
    signal_id: str
    time: str
    price: float
    l2_idx: int
    l1_segment_idx: int
    l0_segment_idx: int
    confirmation_source: str
    target_1: float = 0.0
    target_2: float = 0.0
    target_3: float = 0.0
    stop_loss: float = 0.0
    local_time: str = ""
    market_clock_gap_minutes: float = 0.0

    def state_key(self) -> str:
        return self.logical_key()

    def logical_key(self) -> str:
        return "|".join(
            [
                str(self.symbol),
                str(self.base_level),
                str(self.side),
                str(self.action),
                str(self.setup_type),
                _normalize_signal_time(self.time),
                f"{float(self.price):.8f}",
            ]
        )

    def structural_slot_key(self) -> str:
        if self.confirmation_source == "ea_signal" and self.signal_id:
            return _official_event_slot_key(
                symbol=self.symbol, base_level=self.base_level, side=self.side,
                action=self.action, setup_type=self.setup_type, signal_id=self.signal_id,
            )
        return "|".join(
            [
                str(self.symbol),
                str(self.base_level),
                str(self.side).strip().lower(),
                str(self.action).strip().lower(),
                str(self.setup_type),
                str(int(self.l2_idx)),
                str(int(self.l1_segment_idx)),
                str(int(self.l0_segment_idx)),
                str(self.confirmation_source),
            ]
        )

    def legacy_l0_slot_key(self) -> str:
        if self.confirmation_source == "ea_signal" and self.signal_id:
            return self.structural_slot_key()
        return "|".join(
            [
                str(self.symbol),
                str(self.base_level),
                str(self.side).strip().lower(),
                str(self.action).strip().lower(),
                str(self.setup_type),
                str(int(self.l0_segment_idx)),
            ]
        )

    def family_day_key(self) -> str:
        signal_dt = _parse_datetime(self.time)
        signal_day = signal_dt.strftime("%Y-%m-%d") if signal_dt is not None else _normalize_signal_time(self.time)[:10]
        return "|".join(
            [
                str(self.symbol),
                str(self.base_level),
                str(self.side).strip().lower(),
                str(self.action).strip().lower(),
                str(self.setup_type),
                signal_day,
            ]
        )

    def to_dict(self) -> dict[str, Any]:
        from .mt5_signal_serializers import mt5_signal_push_item_to_dict

        return mt5_signal_push_item_to_dict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MT5SignalPushItem":
        from .mt5_signal_serializers import mt5_signal_push_item_from_dict

        return mt5_signal_push_item_from_dict(data)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _official_event_slot_key(*, symbol: Any, base_level: Any, side: Any, action: Any, setup_type: Any, signal_id: Any) -> str:
    return "|".join(
        [
            "official_event", str(symbol), str(base_level), str(side).strip().lower(),
            str(action).strip().lower(), str(setup_type), str(signal_id),
        ]
    )


def _normalize_signal_time(value: Any) -> str:
    parsed = _parse_datetime(value)
    if parsed is not None:
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    return str(value or "").strip()


def _parse_date(value: Any) -> date | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    if not text:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d %H:%M",
        "%Y-%m-%d",
        "%Y.%m.%d",
    ):
        try:
            return datetime.strptime(text[: len(datetime.now().strftime(fmt))], fmt).date()
        except ValueError:
            continue
    return None


def _parse_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    if not text:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d %H:%M",
        "%Y-%m-%d",
        "%Y.%m.%d",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _manifest_trade_date(manifest: Mapping[str, Any]) -> date:
    return _parse_date(manifest.get("finished_at") or manifest.get("started_at")) or datetime.now().date()


def _manifest_market_date(manifest: Mapping[str, Any]) -> date:
    latest_market_dt: datetime | None = None
    for raw_result in manifest.get("results") or []:
        job_manifest = dict(dict(raw_result or {}).get("manifest") or {})
        actual_end = _parse_datetime(dict(job_manifest.get("actual_range") or {}).get("end"))
        if actual_end is None:
            continue
        if latest_market_dt is None or actual_end > latest_market_dt:
            latest_market_dt = actual_end
    if latest_market_dt is not None:
        return latest_market_dt.date()
    return _manifest_trade_date(manifest)


def _load_json(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.exists():
        return {}
    payload = json.loads(file_path.read_text(encoding="utf-8-sig"))
    return dict(payload) if isinstance(payload, dict) else {}


def load_mt5_signal_push_config(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    return _load_json(path)


def _write_json_atomic(path: str | Path, payload: Mapping[str, Any]) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = file_path.with_suffix(file_path.suffix + ".tmp")
    temp_path.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(file_path)


def _load_state(path: str | Path) -> dict[str, Any]:
    payload = _load_json(path)
    return dict(payload.get("sent") or {})


def _state_record_logical_key(record: Mapping[str, Any]) -> str:
    return "|".join(
        [
            str(record.get("symbol") or ""),
            str(record.get("base_level") or ""),
            str(record.get("side") or "").strip().lower(),
            str(record.get("action") or "").strip().lower(),
            str(record.get("setup_type") or ""),
            _normalize_signal_time(record.get("time")),
            f"{_as_float(record.get('price')):.8f}",
        ]
    )


def _l0_segment_idx_from_signal_id(signal_id: Any) -> int:
    match = re.search(r"(?:seg)?(\d+)_\d{8}_\d{4,6}", str(signal_id or ""))
    if match:
        return _as_int(match.group(1))
    return 0


def _state_record_structural_slot_key(record: Mapping[str, Any]) -> str:
    if str(record.get("confirmation_source") or "") == "ea_signal" and str(record.get("signal_id") or ""):
        return _official_event_slot_key(
            symbol=record.get("symbol"), base_level=record.get("base_level"), side=record.get("side"),
            action=record.get("action"), setup_type=record.get("setup_type"), signal_id=record.get("signal_id"),
        )
    return "|".join(
        [
            str(record.get("symbol") or ""),
            str(record.get("base_level") or ""),
            str(record.get("side") or "").strip().lower(),
            str(record.get("action") or "").strip().lower(),
            str(record.get("setup_type") or ""),
            str(_as_int(record.get("l2_idx"))),
            str(_as_int(record.get("l1_segment_idx"))),
            str(_as_int(record.get("l0_segment_idx"))),
            str(record.get("confirmation_source") or ""),
        ]
    )


def _state_record_legacy_l0_slot_key(record: Mapping[str, Any]) -> str:
    if str(record.get("confirmation_source") or "") == "ea_signal" and str(record.get("signal_id") or ""):
        return _state_record_structural_slot_key(record)
    l0_idx = _as_int(record.get("l0_segment_idx")) or _l0_segment_idx_from_signal_id(record.get("signal_id"))
    return "|".join(
        [
            str(record.get("symbol") or ""),
            str(record.get("base_level") or ""),
            str(record.get("side") or "").strip().lower(),
            str(record.get("action") or "").strip().lower(),
            str(record.get("setup_type") or ""),
            str(l0_idx),
        ]
    )


def _state_record_family_day_key(record: Mapping[str, Any]) -> str:
    signal_dt = _parse_datetime(record.get("time"))
    signal_day = signal_dt.strftime("%Y-%m-%d") if signal_dt is not None else _normalize_signal_time(record.get("time"))[:10]
    return "|".join(
        [
            str(record.get("symbol") or ""),
            str(record.get("base_level") or ""),
            str(record.get("side") or "").strip().lower(),
            str(record.get("action") or "").strip().lower(),
            str(record.get("setup_type") or ""),
            signal_day,
        ]
    )


def _sent_logical_keys(sent_state: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    for raw_record in sent_state.values():
        if isinstance(raw_record, Mapping):
            logical_key = _state_record_logical_key(raw_record)
            if logical_key.strip("|"):
                keys.add(logical_key)
    return keys


def _sent_family_records(sent_state: Mapping[str, Any]) -> dict[str, list[Mapping[str, Any]]]:
    records: dict[str, list[Mapping[str, Any]]] = {}
    for raw_record in sent_state.values():
        if isinstance(raw_record, Mapping):
            family_key = str(raw_record.get("family_day_key") or _state_record_family_day_key(raw_record))
            if family_key.strip("|"):
                records.setdefault(family_key, []).append(raw_record)
    return records


def _sent_structural_slot_keys(sent_state: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    for raw_record in sent_state.values():
        if isinstance(raw_record, Mapping):
            structural_key = _state_record_structural_slot_key(raw_record)
            if structural_key.strip("|0"):
                keys.add(structural_key)
            legacy_key = _state_record_legacy_l0_slot_key(raw_record)
            if legacy_key.strip("|0"):
                keys.add(legacy_key)
    return keys


def _repeat_cooldown_by_action(config: Mapping[str, Any] | None = None) -> dict[str, int]:
    raw = dict(config or {})
    return {
        "enter": int(raw.get("repeat_enter_cooldown_minutes", DEFAULT_ENTER_REPEAT_COOLDOWN_MINUTES)),
        "prepare": int(raw.get("repeat_prepare_cooldown_minutes", DEFAULT_PREPARE_REPEAT_COOLDOWN_MINUTES)),
    }


def _sent_recent_family_match(
    item: MT5SignalPushItem,
    sent_family_records: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    cooldown_minutes: int,
) -> bool:
    if cooldown_minutes <= 0:
        return False
    item_time = _parse_datetime(item.time)
    if item_time is None:
        return False
    for record in sent_family_records.get(item.family_day_key()) or []:
        sent_signal_time = _parse_datetime(record.get("time"))
        if sent_signal_time is None:
            continue
        minutes = abs((item_time - sent_signal_time).total_seconds() / 60.0)
        if minutes <= float(cooldown_minutes):
            return True
    return False


def _save_state(path: str | Path, sent: Mapping[str, Any]) -> None:
    _write_json_atomic(
        path,
        {
            "schema_version": "mt5_signal_push_state_v1",
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "sent": dict(sent),
        },
    )


def _side_label(side: str) -> str:
    return {"buy": "买", "sell": "卖"}.get(str(side or "").strip().lower(), str(side or ""))


def _action_label(action: str) -> str:
    return {"enter": "进", "prepare": "备"}.get(str(action or "").strip().lower(), str(action or ""))


def _setup_label(setup_type: str) -> str:
    return {
        "first_buy_divergence": "一买",
        "second_buy": "二买",
        "third_buy": "三买",
        "first_sell_divergence": "一卖",
        "second_sell": "二卖",
        "third_sell": "三卖",
        "center_below_zd_buy": "中枢下沿买点",
        "center_above_zg_sell": "中枢上沿卖点",
    }.get(str(setup_type or "").strip(), str(setup_type or ""))


def _signal_id_from_event(*, symbol: str, base_level: str, event: Mapping[str, Any]) -> str:
    parts = [
        symbol,
        base_level,
        str(event.get("event_side") or ""),
        str(event.get("event_type") or ""),
        str(event.get("anchor_l0_segment_idx") or event.get("internal_probe_l0_segment_idx") or ""),
        str(event.get("anchor_time") or event.get("confirmation_time") or event.get("event_time") or ""),
    ]
    return "_".join(part.replace(" ", "_").replace(":", "").replace(".", "").replace("-", "") for part in parts)


def _item_from_ea_signal(ea_signal: Mapping[str, Any]) -> MT5SignalPushItem | None:
    if str(ea_signal.get("status") or "") != "ok":
        return None
    signal = dict(ea_signal.get("signal") or {})
    if str(signal.get("action") or "").strip().lower() != "enter":
        return None
    source_event = dict(signal.get("source_event") or {})
    return MT5SignalPushItem(
        symbol=str(signal.get("symbol") or ea_signal.get("symbol") or ""),
        base_level=str(signal.get("base_level") or ea_signal.get("base_level") or ""),
        side=str(signal.get("side") or "").strip().lower(),
        action="enter",
        setup_type=str(signal.get("setup_type") or source_event.get("event_type") or ""),
        signal_id=str(signal.get("signal_id") or signal.get("id") or ""),
        time=str(signal.get("anchor_time") or source_event.get("event_time") or ""),
        price=_as_float(signal.get("anchor_price") or signal.get("entry_price") or source_event.get("event_price")),
        l2_idx=0,
        l1_segment_idx=0,
        l0_segment_idx=_as_int(signal.get("anchor_l0_segment_idx")),
        confirmation_source="ea_signal",
        target_1=_as_float(signal.get("target_1") or signal.get("take_profit_1")),
        target_2=_as_float(signal.get("target_2") or signal.get("take_profit_2")),
        target_3=_as_float(signal.get("target_3")),
        stop_loss=_as_float(signal.get("stop_loss")),
    )


def _items_from_bsp_flow(bsp_flow: Mapping[str, Any], *, symbol: str, base_level: str) -> list[MT5SignalPushItem]:
    items: list[MT5SignalPushItem] = []
    containers = [dict(item) for item in bsp_flow.get("recent_cases") or []]
    selected_case = dict(bsp_flow.get("selected_case") or {})
    if selected_case:
        containers.append(selected_case)
    seen: set[str] = set()
    for case in containers:
        parent_l2 = dict(case.get("parent_l2") or {})
        l2_idx = _as_int(parent_l2.get("idx"))
        for raw_event in case.get("l0_event_analysis") or []:
            event = dict(raw_event or {})
            action = str(event.get("entry_action") or "").strip().lower()
            if action not in {"enter", "prepare"}:
                continue
            if event.get("realtime_tradeable") is False:
                continue
            signal_id = _signal_id_from_event(symbol=symbol, base_level=base_level, event=event)
            if signal_id in seen:
                continue
            seen.add(signal_id)
            items.append(
                MT5SignalPushItem(
                    symbol=str(symbol),
                    base_level=str(base_level),
                    side=str(event.get("event_side") or "").strip().lower(),
                    action=action,
                    setup_type=str(event.get("event_type") or ""),
                    signal_id=signal_id,
                    time=str(event.get("anchor_time") or event.get("confirmation_time") or event.get("event_time") or ""),
                    price=_as_float(event.get("anchor_price") or event.get("confirmation_price") or event.get("event_price")),
                    l2_idx=l2_idx,
                    l1_segment_idx=_as_int(event.get("l1_segment_idx")),
                    l0_segment_idx=_as_int(
                        event.get("anchor_l0_segment_idx")
                        or event.get("internal_end_l0_segment_idx")
                        or event.get("internal_probe_l0_segment_idx")
                    ),
                    confirmation_source=(
                        "internal_end"
                        if bool(event.get("internal_end_ready"))
                        else "internal_probe"
                        if bool(event.get("internal_probe_ready"))
                        else "l0_path"
                    ),
                    target_1=_as_float(event.get("target_1")),
                    target_2=_as_float(event.get("target_2")),
                    target_3=_as_float(event.get("target_3")),
                    stop_loss=_as_float(event.get("stop_loss")),
                )
            )
    return items


def _signal_age_minutes(*, signal_time: str, latest_market_time: datetime | None) -> float | None:
    if latest_market_time is None:
        return None
    signal_dt = _parse_datetime(signal_time)
    if signal_dt is None:
        return None
    return float((latest_market_time - signal_dt).total_seconds() / 60.0)


def _manifest_clock_time(manifest: Mapping[str, Any]) -> datetime:
    return _parse_datetime(manifest.get("finished_at") or manifest.get("started_at")) or datetime.now()


def _market_clock_gap_minutes(*, manifest_clock_time: datetime, latest_market_time: datetime | None) -> float | None:
    if latest_market_time is None:
        return None
    return float((manifest_clock_time - latest_market_time).total_seconds() / 60.0)


def _estimated_local_signal_time(
    *,
    signal_time: str,
    manifest_clock_time: datetime,
    latest_market_time: datetime | None,
) -> str:
    signal_dt = _parse_datetime(signal_time)
    if signal_dt is None or latest_market_time is None:
        return ""
    server_to_local_offset = manifest_clock_time - latest_market_time
    return (signal_dt + server_to_local_offset).strftime("%Y-%m-%d %H:%M:%S")


def _annotate_item_clock(
    item: MT5SignalPushItem,
    *,
    manifest_clock_time: datetime,
    latest_market_time: datetime | None,
) -> MT5SignalPushItem:
    gap_minutes = _market_clock_gap_minutes(manifest_clock_time=manifest_clock_time, latest_market_time=latest_market_time)
    return replace(
        item,
        local_time=_estimated_local_signal_time(
            signal_time=item.time,
            manifest_clock_time=manifest_clock_time,
            latest_market_time=latest_market_time,
        ),
        market_clock_gap_minutes=float(gap_minutes or 0.0),
    )


def _signal_age_limit_by_action(config: Mapping[str, Any] | None = None) -> dict[str, int]:
    raw = dict(config or {})
    return {
        "enter": int(raw.get("max_enter_age_minutes", DEFAULT_MAX_ENTER_SIGNAL_AGE_MINUTES)),
        "prepare": int(raw.get("max_prepare_age_minutes", DEFAULT_MAX_PREPARE_SIGNAL_AGE_MINUTES)),
    }


def collect_mt5_signal_items_from_manifest(
    manifest: Mapping[str, Any],
    *,
    actions: Sequence[str] = ("enter", "prepare"),
    signal_date: date | str | None = None,
    max_age_minutes_by_action: Mapping[str, int] | None = None,
    max_market_clock_gap_minutes: int | None = None,
) -> list[MT5SignalPushItem]:
    allowed_actions = {str(item).strip().lower() for item in actions}
    target_date = _parse_date(signal_date) if signal_date is not None else None
    age_limits = {str(key).strip().lower(): max(0, int(value)) for key, value in dict(max_age_minutes_by_action or {}).items()}
    collected: list[MT5SignalPushItem] = []
    manifest_clock_time = _manifest_clock_time(manifest)
    market_gap_limit = None if max_market_clock_gap_minutes is None else max(0, int(max_market_clock_gap_minutes))
    for raw_result in manifest.get("results") or []:
        result = dict(raw_result or {})
        if not result.get("ok"):
            continue
        job_manifest = dict(result.get("manifest") or {})
        files = dict(job_manifest.get("files") or {})
        symbol = str(job_manifest.get("symbol") or result.get("symbol") or "")
        base_level = str(job_manifest.get("base_level") or result.get("base_level") or "")
        latest_market_time = _parse_datetime(dict(job_manifest.get("actual_range") or {}).get("end"))
        market_gap = _market_clock_gap_minutes(manifest_clock_time=manifest_clock_time, latest_market_time=latest_market_time)
        if market_gap_limit is not None and (market_gap is None or market_gap < 0 or market_gap > market_gap_limit):
            continue
        ea_path = str(files.get("local_ea_signal_json") or "")
        bsp_path = str(files.get("local_bsp_flow_json") or "")
        ea_item = _item_from_ea_signal(_load_json(ea_path)) if ea_path else None
        if ea_item is not None and ea_item.action in allowed_actions:
            age_minutes = _signal_age_minutes(signal_time=ea_item.time, latest_market_time=latest_market_time)
            age_limit = age_limits.get(ea_item.action)
            if age_limit is not None and (age_minutes is None or age_minutes < 0 or age_minutes > age_limit):
                ea_item = None
        if ea_item is not None:
            collected.append(_annotate_item_clock(ea_item, manifest_clock_time=manifest_clock_time, latest_market_time=latest_market_time))
        if bsp_path:
            for item in _items_from_bsp_flow(_load_json(bsp_path), symbol=symbol, base_level=base_level):
                if item.action in allowed_actions:
                    age_minutes = _signal_age_minutes(signal_time=item.time, latest_market_time=latest_market_time)
                    age_limit = age_limits.get(item.action)
                    if age_limit is not None and (age_minutes is None or age_minutes < 0 or age_minutes > age_limit):
                        continue
                    collected.append(_annotate_item_clock(item, manifest_clock_time=manifest_clock_time, latest_market_time=latest_market_time))
    dedup: dict[str, MT5SignalPushItem] = {}
    rank = {"enter": 0, "prepare": 1}
    source_rank = {"internal_end": 0, "ea_signal": 1, "internal_probe": 2, "l0_path": 3}
    for item in collected:
        if target_date is not None and _parse_date(item.time) != target_date:
            continue
        key = item.structural_slot_key()
        existing = dedup.get(key)
        if existing is None:
            dedup[key] = item
            continue
        item_rank = (rank.get(item.action, 9), source_rank.get(item.confirmation_source, 9))
        existing_rank = (rank.get(existing.action, 9), source_rank.get(existing.confirmation_source, 9))
        if item_rank < existing_rank:
            dedup[key] = item
            continue
        if item_rank == existing_rank:
            item_time = _parse_datetime(item.time)
            existing_time = _parse_datetime(existing.time)
            if item_time is not None and (existing_time is None or item_time > existing_time):
                dedup[key] = item
    return sorted(dedup.values(), key=lambda item: (rank.get(item.action, 9), item.symbol, item.base_level, item.time))


def render_mt5_signal_message(items: Sequence[MT5SignalPushItem]) -> str:
    enter = [item for item in items if item.action == "enter"]
    prepare = [item for item in items if item.action == "prepare"]
    lines = [
        "<b>MT5买卖点信号</b>",
        f"进：{len(enter)}｜备：{len(prepare)}",
    ]
    for title, rows in (("【进】当前可执行", enter), ("【备】观察信号", prepare)):
        lines.extend(["", f"<b>{title}</b>"])
        if rows:
            for idx, item in enumerate(rows, start=1):
                lines.append(
                    f"{idx}. <b>{html.escape(item.symbol)}</b> {html.escape(item.base_level)}｜"
                    f"{html.escape(_side_label(item.side))}｜{html.escape(_setup_label(item.setup_type))}｜"
                    f"状态：{html.escape(_action_label(item.action))}"
                )
                lines.append(
                    f"   时间(MT5)：{html.escape(item.time)}"
                    f"{'｜本地估算：' + html.escape(item.local_time) if item.local_time else ''}｜价格：{item.price:.5f}｜"
                    f"L2-{item.l2_idx}｜L1-{item.l1_segment_idx}｜L0-{item.l0_segment_idx}｜"
                    f"{html.escape(item.confirmation_source)}"
                )
                target_parts = []
                if item.target_1 > 0:
                    target_parts.append(f"T1 {item.target_1:.5f}")
                if item.target_2 > 0:
                    target_parts.append(f"T2 {item.target_2:.5f}")
                if item.target_3 > 0:
                    target_parts.append(f"T3 {item.target_3:.5f}")
                if item.stop_loss > 0:
                    target_parts.append(f"SL {item.stop_loss:.5f}")
                if target_parts:
                    lines.append("   Targets: " + " | ".join(target_parts))
        else:
            lines.append("今日暂无")
    return "\n".join(lines)


def _limit_items(
    items: Sequence[MT5SignalPushItem],
    *,
    max_enter_items: int,
    max_prepare_items: int,
) -> list[MT5SignalPushItem]:
    enter = [item for item in items if item.action == "enter"][: max(0, int(max_enter_items))]
    prepare = [item for item in items if item.action == "prepare"][: max(0, int(max_prepare_items))]
    return [*enter, *prepare]


def push_mt5_signals_from_manifest(
    *,
    manifest: Mapping[str, Any],
    config: Mapping[str, Any],
) -> dict[str, Any]:
    if not bool(config.get("enabled", True)):
        return {"enabled": False, "sent": False, "reason": "disabled"}
    actions = [str(item) for item in config.get("actions") or ["enter", "prepare"]]
    only_today = bool(config.get("only_today", True))
    signal_date = _parse_date(config.get("signal_date")) if config.get("signal_date") else _manifest_market_date(manifest)
    age_limits = _signal_age_limit_by_action(config)
    repeat_cooldowns = _repeat_cooldown_by_action(config)
    raw_market_clock_gap_limit = config.get("max_market_clock_gap_minutes", DEFAULT_MAX_MARKET_CLOCK_GAP_MINUTES)
    max_market_clock_gap_minutes = None if raw_market_clock_gap_limit is None else int(raw_market_clock_gap_limit)
    items = collect_mt5_signal_items_from_manifest(
        manifest,
        actions=actions,
        signal_date=signal_date if only_today else None,
        max_age_minutes_by_action=age_limits,
        max_market_clock_gap_minutes=max_market_clock_gap_minutes,
    )
    state_path = Path(str(config.get("state_path") or "artifacts/mt5_signal_push_state.json"))
    state_exists = state_path.exists()
    sent_state = _load_state(state_path)
    sent_logical_keys = _sent_logical_keys(sent_state)
    sent_structural_slot_keys = _sent_structural_slot_keys(sent_state)
    sent_family_records = _sent_family_records(sent_state)
    if items and not state_exists and not bool(config.get("send_existing_on_first_run", False)):
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for item in items:
            sent_state[item.state_key()] = {
                "sent_at": now,
                "primed": True,
                "symbol": item.symbol,
                "base_level": item.base_level,
                "side": item.side,
                "action": item.action,
                "setup_type": item.setup_type,
                "signal_id": item.signal_id,
                "time": item.time,
                "price": item.price,
                "l2_idx": item.l2_idx,
                "l1_segment_idx": item.l1_segment_idx,
                "l0_segment_idx": item.l0_segment_idx,
                "confirmation_source": item.confirmation_source,
                "structural_slot_key": item.structural_slot_key(),
                "legacy_l0_slot_key": item.legacy_l0_slot_key(),
                "family_day_key": item.family_day_key(),
            }
        _save_state(state_path, sent_state)
        return {
            "enabled": True,
            "sent": False,
            "reason": "first_run_state_primed",
            "candidate_count": int(len(items)),
            "pending_count": 0,
            "signal_date": signal_date.isoformat() if only_today else "",
            "max_enter_age_minutes": int(age_limits["enter"]),
            "max_prepare_age_minutes": int(age_limits["prepare"]),
            "repeat_enter_cooldown_minutes": int(repeat_cooldowns["enter"]),
            "repeat_prepare_cooldown_minutes": int(repeat_cooldowns["prepare"]),
            "state_path": str(state_path),
        }
    pending = [
        item
        for item in items
        if item.state_key() not in sent_state
        and item.logical_key() not in sent_logical_keys
        and item.structural_slot_key() not in sent_structural_slot_keys
        and item.legacy_l0_slot_key() not in sent_structural_slot_keys
        and not _sent_recent_family_match(
            item,
            sent_family_records,
            cooldown_minutes=repeat_cooldowns.get(item.action, 0),
        )
    ]
    if not pending:
        return {
            "enabled": True,
            "sent": False,
            "reason": "no_new_signal",
            "candidate_count": int(len(items)),
            "pending_count": 0,
            "signal_date": signal_date.isoformat() if only_today else "",
            "max_enter_age_minutes": int(age_limits["enter"]),
            "max_prepare_age_minutes": int(age_limits["prepare"]),
            "repeat_enter_cooldown_minutes": int(repeat_cooldowns["enter"]),
            "repeat_prepare_cooldown_minutes": int(repeat_cooldowns["prepare"]),
        }
    send_items = _limit_items(
        pending,
        max_enter_items=int(config.get("max_enter_items", 20)),
        max_prepare_items=int(config.get("max_prepare_items", 20)),
    )
    if not send_items:
        return {
            "enabled": True,
            "sent": False,
            "reason": "filtered_by_limit",
            "candidate_count": int(len(items)),
            "pending_count": int(len(pending)),
            "signal_date": signal_date.isoformat() if only_today else "",
            "max_enter_age_minutes": int(age_limits["enter"]),
            "max_prepare_age_minutes": int(age_limits["prepare"]),
            "repeat_enter_cooldown_minutes": int(repeat_cooldowns["enter"]),
            "repeat_prepare_cooldown_minutes": int(repeat_cooldowns["prepare"]),
        }
    tg_path = Path(str(config.get("telegram_config_path") or "config/telegram.local.json"))
    creds = load_telegram_config(tg_path)
    client = TelegramClient(bot_token=creds["bot_token"], chat_id=creds["chat_id"])
    message = render_mt5_signal_message(send_items)
    response = client.send_message(message)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for item in send_items:
        sent_state[item.state_key()] = {
            "sent_at": now,
            "symbol": item.symbol,
            "base_level": item.base_level,
            "side": item.side,
            "action": item.action,
            "setup_type": item.setup_type,
            "signal_id": item.signal_id,
            "time": item.time,
            "price": item.price,
            "l2_idx": item.l2_idx,
            "l1_segment_idx": item.l1_segment_idx,
            "l0_segment_idx": item.l0_segment_idx,
            "confirmation_source": item.confirmation_source,
            "structural_slot_key": item.structural_slot_key(),
            "legacy_l0_slot_key": item.legacy_l0_slot_key(),
            "family_day_key": item.family_day_key(),
        }
    _save_state(state_path, sent_state)
    return {
        "enabled": True,
        "sent": True,
        "candidate_count": int(len(items)),
        "pending_count": int(len(pending)),
        "sent_count": int(len(send_items)),
        "signal_date": signal_date.isoformat() if only_today else "",
        "max_enter_age_minutes": int(age_limits["enter"]),
        "max_prepare_age_minutes": int(age_limits["prepare"]),
        "repeat_enter_cooldown_minutes": int(repeat_cooldowns["enter"]),
        "repeat_prepare_cooldown_minutes": int(repeat_cooldowns["prepare"]),
        "message_id": int(dict(response.get("result") or {}).get("message_id") or 0),
        "state_path": str(state_path),
    }
