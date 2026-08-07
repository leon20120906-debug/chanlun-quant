from __future__ import annotations

from pathlib import Path

import chan_bsp
import chan_bsp.online as online
from chan_bsp import detect_second_class_events


SRC_ROOT = Path(__file__).parents[1] / "src"


def test_retired_class_two_research_layer_has_no_modules_or_public_api() -> None:
    retired_detector = "second" + "_class_style"
    retired_journal = "research" + "_journal"
    retired_observer = retired_detector + "_observer"

    assert not (SRC_ROOT / "chan_bsp" / f"{retired_detector}.py").exists()
    assert not (SRC_ROOT / "chan_bsp" / "online" / f"{retired_journal}.py").exists()
    assert not (SRC_ROOT / "chan_bsp" / "online" / f"{retired_observer}.py").exists()
    assert not hasattr(chan_bsp, "detect_" + retired_detector + "_events")
    assert not hasattr(online, "OnlineSecondClassStyleOrchestrator")
    assert not hasattr(online, "observe_prospective_" + retired_detector + "_setups")


def test_formal_second_class_detector_remains_available() -> None:
    assert callable(detect_second_class_events)
