"""Local materialization for visible shadow notices."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


PROJECT = Path(__file__).resolve().parents[1]
for child in ("delivery/src", "rust_core/src", "tools"):
    sys.path.insert(0, str(PROJECT / child))

from nested_predictive_replay import (  # noqa: E402
    PredictiveReplay,
    _announce_visible_notice,
    _materialize_visible_notices,
    _visible_notice_message,
)


def notice(event_type, suffix, **extra):
    return {
        "event_id": "vsh_" + suffix * 32,
        "event_type": event_type,
        "opportunity_id": "thirdwatch_test",
        "market_cutoff": "2026-05-19 19:35:00",
        "source_revision": "source",
        "execution_allowed": False,
        "mode": "shadow",
        "close": 4507.11,
        "bsp_code": "3S",
        "anchor": ["2026-05-19 19:32:00", 4512.07],
        "notification_key": "notify|LOCAL_TIMING",
        "formal_bsp": False,
        **extra,
    }


class VisibleNoticeDeliveryTests(unittest.TestCase):
    def test_restart_at_next_close_recovers_committed_ledger_notice_once(self):
        event = notice("LOCAL_TIMING_SHADOW_NOTICE", "9")

        class CommittedLedger:
            def __init__(self):
                self.state = {
                    "events": [event],
                    "last_result": {"new_events": []},
                }

            def observe(self, view, clock, bar):
                return {"duplicate": False, "new_events": []}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def replay_at(cutoff, opened):
                replay = PredictiveReplay(
                    root,
                    symbol="XAUUSD",
                    base_level="1M",
                    contraction_bars=2,
                )
                replay.visible_observer = CommittedLedger()
                output = io.StringIO()
                with mock.patch(
                    "chan_bsp.online.predictive_observation_view.build_observation_view",
                    return_value={"third_observations": []},
                ), contextlib.redirect_stderr(output):
                    replay._observe_visible(
                        {"closed_bar_time": cutoff, "terminal_source": {}},
                        [{"time": opened, "close": 4507.11}],
                        {},
                        {},
                        {},
                        None,
                        {
                            "as_of_bar_seq": 1,
                            "as_of_bar_close_time": cutoff,
                            "snapshot_revision": "source",
                        },
                    )
                return output.getvalue()

            recovered = replay_at(
                "2026-05-19 19:36:00", "2026-05-19 19:35:00"
            )
            repeated = replay_at(
                "2026-05-19 19:37:00", "2026-05-19 19:36:00"
            )
            self.assertIn("补齐先前已记录的影子通知", recovered)
            self.assertIn(event["market_cutoff"], recovered)
            self.assertEqual(repeated, "")
            self.assertTrue(
                (
                    root
                    / "predictive_visible_shadow"
                    / "events"
                    / (event["event_id"] + ".json")
                ).is_file()
            )

    def test_narrow_terminal_does_not_block_a_durable_notice(self):
        class AsciiTerminal:
            encoding = "ascii"

            def __init__(self):
                self.value = ""

            def write(self, value):
                value.encode(self.encoding)
                self.value += value

            def flush(self):
                pass

        event = notice("FORECAST_SHADOW_NOTICE", "f")
        with tempfile.TemporaryDirectory() as directory:
            record, = _materialize_visible_notices(Path(directory), [event])
            terminal = AsciiTerminal()
            with mock.patch.object(sys, "stderr", terminal):
                _announce_visible_notice(record, "XAUUSD", "1M")
            self.assertIn(r"\u5f71\u5b50\u9884\u6d4b", terminal.value)

    def test_visible_replay_path_announces_only_the_new_local_file(self):
        event = notice("LOCAL_TIMING_SHADOW_NOTICE", "e")

        class FakeLedger:
            def __init__(self):
                self.state = {"last_result": {"new_events": [event]}}
                self.calls = 0

            def observe(self, view, clock, bar):
                self.calls += 1
                return (
                    {"duplicate": False, "new_events": [event]}
                    if self.calls == 1
                    else {"duplicate": True, "new_events": []}
                )

        with tempfile.TemporaryDirectory() as directory:
            replay = PredictiveReplay(
                Path(directory),
                symbol="XAUUSD",
                base_level="1M",
                contraction_bars=2,
            )
            replay.visible_observer = FakeLedger()
            prefix = {
                "closed_bar_time": "2026-05-19 19:35:00",
                "terminal_source": {},
            }
            visible = [{"time": "2026-05-19 19:34:00", "close": 4507.11}]
            clock = {
                "as_of_bar_seq": 1,
                "as_of_bar_close_time": prefix["closed_bar_time"],
                "snapshot_revision": "source",
            }
            output = io.StringIO()
            with mock.patch(
                "chan_bsp.online.predictive_observation_view.build_observation_view",
                return_value={"third_observations": []},
            ), contextlib.redirect_stderr(output):
                replay._observe_visible(
                    prefix, visible, {}, {}, {}, None, clock
                )
                replay._observe_visible(
                    prefix, visible, {}, {}, {}, None, clock
                )
            lines = [line for line in output.getvalue().splitlines() if line]
            self.assertEqual(len(lines), 1)
            self.assertIn("XAUUSD / 1M", lines[0])
            self.assertIn("三卖首次择时", lines[0])
            self.assertEqual(
                len(
                    list(
                        (
                            Path(directory)
                            / "predictive_visible_shadow"
                            / "events"
                        ).glob("*.json")
                    )
                ),
                1,
            )

    def test_initial_and_revision_are_materialized_once_and_recoverable(self):
        initial = notice(
            "LOCAL_TIMING_SHADOW_NOTICE",
            "a",
            anchor=["2026-05-19 18:31:00", 4507.22],
        )
        revision = notice(
            "LOCAL_TIMING_REVISION_SHADOW_NOTICE",
            "b",
            original_notice_id=initial["event_id"],
            replaces_event_id=initial["event_id"],
            previous_anchor=initial["anchor"],
            previous_anchor_broken_at="2026-05-19 18:58:00",
            revision_no=1,
            original_notification_key=initial["notification_key"],
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            written = _materialize_visible_notices(root, [initial, revision])
            self.assertEqual(
                [row["action"] for row in written],
                ["observe_local_timing", "revise_local_timing_anchor"],
            )
            message = _visible_notice_message(written[1], "XAUUSD", "1M")
            self.assertIn("三卖择时第1次修正", message)
            self.assertIn("4507.22", message)
            self.assertIn("4512.07", message)
            small_price = json.loads(json.dumps(written[1]))
            small_price["event"]["previous_anchor"][1] = 0.60123
            small_price["event"]["anchor"][1] = 0.60456
            precise = _visible_notice_message(
                small_price, "NZDUSD", "1M"
            )
            self.assertIn("NZDUSD / 1M", precise)
            self.assertIn("0.60123", precise)
            self.assertIn("0.60456", precise)
            self.assertEqual(_materialize_visible_notices(root, [initial, revision]), [])

            revision_path = root / "events" / (revision["event_id"] + ".json")
            revision_path.unlink()
            restored = _materialize_visible_notices(root, [revision])
            self.assertEqual(len(restored), 1)
            self.assertEqual(
                json.loads(revision_path.read_text(encoding="utf-8"))["event"],
                revision,
            )

    def test_existing_conflicting_event_is_rejected_without_output(self):
        event = notice("FORECAST_SHADOW_NOTICE", "c")
        earlier = notice("LOCAL_TIMING_SHADOW_NOTICE", "8")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _materialize_visible_notices(root, [event])
            path = root / "events" / (event["event_id"] + ".json")
            record = json.loads(path.read_text(encoding="utf-8"))
            record["action"] = "wrong"
            path.write_text(json.dumps(record), encoding="utf-8")
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                with self.assertRaisesRegex(
                    ValueError, "visible_shadow_notice_materialization_conflict"
                ):
                    _materialize_visible_notices(root, [earlier, event])
            self.assertEqual(stream.getvalue(), "")
            self.assertFalse(
                (
                    root
                    / "events"
                    / (earlier["event_id"] + ".json")
                ).exists()
            )

    def test_revision_requires_a_complete_replacement_chain(self):
        event = notice("LOCAL_TIMING_REVISION_SHADOW_NOTICE", "d")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(
                ValueError, "visible_shadow_timing_revision_fields_missing"
            ):
                _materialize_visible_notices(Path(directory), [event])


if __name__ == "__main__":
    unittest.main()
