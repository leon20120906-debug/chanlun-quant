from __future__ import annotations

from typing import Any

ENTRY_ACTION_LABEL = {
    "enter": "进入",
    "prepare": "准备",
    "wait": "等待",
}

BUY_BSP_TYPE_BY_BUY_TYPE = {
    "FIRST_BUY": "first_buy_divergence",
    "FIRST_BUY_CONSOLIDATION": "first_buy_consolidation",
    "SECOND_BUY": "second_buy",
    "FIRST_CENTER_THIRD_BUY": "third_buy",
    "CENTER_LOWER_EDGE_BUY": "center_lower_edge_buy",
    "CROSS_L2_THIRD_BUY": "cross_l2_third_buy",
    "CROSS_L2_CENTER_LOWER_EDGE_BUY": "cross_l2_center_lower_edge_buy",
}
BUY_TYPE_BY_BSP_TYPE = {value: key for key, value in BUY_BSP_TYPE_BY_BUY_TYPE.items()}
BUY_TYPE_BY_BSP_TYPE["first_buy_consolidation"] = "FIRST_BUY"
BUY_TYPE_BY_BSP_TYPE["center_below_zd_buy"] = "CENTER_LOWER_EDGE_BUY"

SELL_BSP_TYPE_BY_SELL_TYPE = {
    "FIRST_SELL": "first_sell_divergence",
    "FIRST_SELL_CONSOLIDATION": "first_sell_consolidation",
    "SECOND_SELL": "second_sell",
    "FIRST_CENTER_THIRD_SELL": "third_sell",
    "CENTER_UPPER_EDGE_SELL": "center_upper_edge_sell",
    "CROSS_L2_THIRD_SELL": "cross_l2_third_sell",
    "CROSS_L2_CENTER_UPPER_EDGE_SELL": "cross_l2_center_upper_edge_sell",
}
SELL_TYPE_BY_BSP_TYPE = {value: key for key, value in SELL_BSP_TYPE_BY_SELL_TYPE.items()}
SELL_TYPE_BY_BSP_TYPE["first_sell_consolidation"] = "FIRST_SELL"
SELL_TYPE_BY_BSP_TYPE["center_above_zg_sell"] = "CENTER_UPPER_EDGE_SELL"


def entry_label_from_action(action: Any) -> str:
    text = str(action or "")
    return ENTRY_ACTION_LABEL.get(text, text)


def signal_bucket_from_entry_action(action: Any) -> str:
    return "enter" if str(action or "") == "enter" else "watch"


def buy_type_from_bsp_type(bsp_type: Any) -> str:
    return BUY_TYPE_BY_BSP_TYPE.get(str(bsp_type or ""), "")


def bsp_type_from_buy_type(buy_type: Any) -> str:
    return BUY_BSP_TYPE_BY_BUY_TYPE.get(str(buy_type or ""), "")


def sell_type_from_bsp_type(bsp_type: Any) -> str:
    return SELL_TYPE_BY_BSP_TYPE.get(str(bsp_type or ""), "")


def bsp_type_from_sell_type(sell_type: Any) -> str:
    return SELL_BSP_TYPE_BY_SELL_TYPE.get(str(sell_type or ""), "")
