from ._release import R4F_ENABLED, __version__

if R4F_ENABLED:
    # Match the accepted pure Python graph in both cycle and minute processes.
    import sys
    sys.modules[__name__ + ".pipeline._candidate_binding"] = None

from .api import (
    build_official_l0_to_l4_from_segments,
    compute_level0_from_front_half_snapshot,
    build_level0_segments_payload,
    build_level0_segments_payload_from_klines,
    compute_level0_from_klines,
)

__all__ = [
    "build_official_l0_to_l4_from_segments",
    "build_level0_segments_payload",
    "build_level0_segments_payload_from_klines",
    "compute_level0_from_klines",
    "compute_level0_from_front_half_snapshot",
]
