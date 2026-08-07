from __future__ import annotations

from typing import Any, Mapping

from ...io.models import SegmentRecord, ZSRecord
from .legacy import run_legacy_l0_to_l1_rules
from .types import LegacyRunner, MovementItems


def run_l0_to_l1_rules(
    *,
    profile: str,
    source_segments: list[SegmentRecord],
    source_zs: list[ZSRecord],
    strict_center_module: Mapping[str, Any] | None,
    legacy_runner: LegacyRunner,
) -> tuple[MovementItems, str]:
    profile_text = str(profile or "legacy").strip().lower()
    if profile_text == "legacy":
        return run_legacy_l0_to_l1_rules(
            source_segments=source_segments,
            source_zs=source_zs,
            strict_center_module=strict_center_module,
            legacy_runner=legacy_runner,
        )
    raise ValueError(f"unsupported l0->l1 profile: {profile}")

