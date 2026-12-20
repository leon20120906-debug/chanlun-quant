"""Project release identity, independent of cache and wire-schema versions."""

import os

R4F_RULE = "ver9_v71_r4f_guarded_chronological"
R4F_ENABLED = (
    os.environ.get("CHAN_MT5_R4F") == "1"
    and os.environ.get("CHAN_L0_RULESET", "ver9") == "ver9"
    and os.environ.get("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible") == "legacy_compatible"
)

__version__ = "70.0.1"
RELEASE_LABEL = "V70.0.1"
PROJECT_VERSION = f"chan.py_ver9_{RELEASE_LABEL}"
EXPECTED_RULE_VERSION = "ver9_legal_whole_priority_v70_earlier_extreme_boundary"

if R4F_ENABLED:
    __version__ = "71.0.0+r4f"
    RELEASE_LABEL = "V71_R4F"
    PROJECT_VERSION = f"chan.py_ver9_{RELEASE_LABEL}"
    EXPECTED_RULE_VERSION = R4F_RULE
