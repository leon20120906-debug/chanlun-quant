from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


RAW_SEGMENT_FIELDS = (
    "idx",
    "begin_idx",
    "end_idx",
    "t1",
    "t2",
    "p1",
    "p2",
    "high",
    "low",
    "dir",
    "is_sure",
)

STRUCTURE_FIELDS = (
    "idx",
    "structure_type",
    "structure_owner_zs_idx",
)

STRICT_STRUCTURE_FIELDS = (
    "idx",
    "strict_structure_type",
    "strict_structure_owner_zs_idx",
)


def compact_segments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {key: item[key] for key in RAW_SEGMENT_FIELDS}
        for item in payload["data"]["segments"]
    ]


def compact_optional_fields(item: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {key: item[key] for key in fields if key in item}


def compact_structure_tags(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        compact_optional_fields(item, STRUCTURE_FIELDS)
        for item in payload["data"]["segments"]
    ]


def compact_strict_structure_tags(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        compact_optional_fields(item, STRICT_STRUCTURE_FIELDS)
        for item in payload["data"]["segments"]
    ]


def compact_zs(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return payload["data"]["zs"]


def compact_bsps(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return payload["data"]["bsps"]


def first_diff(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> dict[str, Any] | None:
    for idx, (lhs, rhs) in enumerate(zip(left, right)):
        if lhs != rhs:
            return {"idx": idx, "left": lhs, "right": rhs}
    if len(left) != len(right):
        return {"idx": min(len(left), len(right)), "left_len": len(left), "right_len": len(right)}
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare Version 5 Level0 with Rust back-half output")
    parser.add_argument("--version5", required=True, type=Path)
    parser.add_argument("--rust", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    version5 = load_json(args.version5)
    rust = load_json(args.rust)
    rust_level0 = rust["final_level0"]
    checks = {
        "segments": (compact_segments(version5), compact_segments(rust_level0)),
        "zs": (compact_zs(version5), rust["seg_zs"]),
        "bsps": (compact_bsps(version5), rust["seg_bsps"]),
        "structure_tags": (
            compact_structure_tags(version5),
            compact_structure_tags(rust_level0),
        ),
        "strict_structure_tags": (
            compact_strict_structure_tags(version5),
            compact_strict_structure_tags(rust_level0),
        ),
        "strict_center_module": (
            version5["data"]["meta"]["strict_center_module"],
            rust_level0["data"]["meta"]["strict_center_module"],
        ),
    }
    report = {
        name: {
            "equal": left == right,
            "left_count": len(left) if isinstance(left, list) else None,
            "right_count": len(right) if isinstance(right, list) else None,
            "first_diff": first_diff(left, right) if isinstance(left, list) and isinstance(right, list) else None,
        }
        for name, (left, right) in checks.items()
    }
    report["final_json_equal"] = version5 == rust_level0
    report["current_blocks_equal"] = bool(
        all(item["equal"] for item in report.values() if isinstance(item, dict))
        and report["final_json_equal"]
    )

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
