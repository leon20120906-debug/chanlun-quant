from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import RecursiveResult
from .schema import validate_recursive_payload


def dump_json_object(payload: dict[str, Any], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def dump_result_json(result: RecursiveResult | dict[str, Any], output_path: str | Path) -> Path:
    payload = result.to_dict() if isinstance(result, RecursiveResult) else result
    validate_recursive_payload(payload)
    return dump_json_object(payload, output_path)


def load_result_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
