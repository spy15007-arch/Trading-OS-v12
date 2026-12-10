import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import run_after_hours_radar as radar
from run_after_hours_radar import (
    classify_history_quality,
    classify_scan_status,
    latest_completed_as_of,
    market_regime_from_history,
)
from run_scan import build_markdown, print_results


IST = ZoneInfo("Asia/Kolkata")


class AfterHoursRadarTests(unittest.TestCase):
    def test_in_session_scan_uses_prior_calendar_day_cutoff(self):
        now = datetime(2026, 12, 7, 11, 0, tzinfo=IST)
        self.assertEqual(latest_completed_as_of(now).date().isoformat(), "2026-12-06")

    def test_after_close_scan_can_use_current_session_cutoff(self):
        now = datetime(2026, 12, 7, 18, 0, tzinfo=IST)
        self.assertEqual(latest_completed_as_of(now).date().isoformat(), "2026-12-07")

    def test_weekend_scan_keeps_weekend_cutoff_for_provider_latest_bar_resolution(self):
        now = datetime(2026, 12, 12, 10, 0, tzinfo=IST)
        self.assertEqual(latest_completed_as_of(now).date().isoformat(), "2026-12-12")

    def test_history_quality_distinguishes_short_but_fresh_history(self):
        self.assertEqual(classify_history_quality(180, True), "INSUFFICIENT_HISTORY")
        self.assertEqual(classify_history_quality(220, True), "VALID")
        self.assertEqual(classify_history_quality(240, False), "INVALID_OR_STALE")

    def test_scan_status_is_complete_when_coverage_and_core_pass(self):
        self.assertEqual(classify_scan_status(751, 1.0, []), "COMPLETE")

    def test_scan_status_is_partial_when_coverage_is_below_threshold(self):
        self.assertEqual(classify_scan_status(700, 700 / 751, []), "PARTIAL")

    def test_scan_status_is_partial_when_core_constituents_are_missing(self):
        self.assertEqual(classify_scan_status(729, 0.97, ["CORE1"]), "PARTIAL")

    def test_scan_status_is_incomplete_when_no_stock_history_is_valid(self):
        self.assertEqual(classify_scan_status(0, 0.0, ["CORE1"]), "INCOMPLETE")

    def test_partial_markdown_publishes_ranked_shortlist_and_discloses_coverage(self):
        candidate = {
            "symbol": "ABC", "setup": "PRE-BREAKOUT", "score": 82,
            "price": 100, "breakout_pct": 1.2, "rsi": 61, "rvol": 1.5,
            "entry": 101, "stop_loss": 97, "risk": 4,
            "target_1": 105, "target_2": 109, "target_3": 113, "target_4": 117,
        }
        markdown = build_markdown(
            [candidate], "BULLISH", "PARTIAL", "729/751 (97.1%)",
            {"stocks_in_universe": 751, "valid_data_count": 729,
             "raw_setup_count": 1, "missing_data_count": 22},
        )
        self.assertIn("PARTIAL COVERAGE", markdown)
        self.assertIn("## Ranked shortlist", markdown)
        self.assertIn("| 1 | ABC | PRE-BREAKOUT |", markdown)
        self.assertIn("Unavailable histories: 22", markdown)

    def test_partial_console_output_does_not_suppress_candidates(self):
        candidate = {
            "symbol": "ABC", "setup": "PRE-BREAKOUT", "score": 82,
            "price": 100, "rsi": 61, "rvol": 1.5,
        }
        output = io.StringIO()
        with redirect_stdout(output):
            print_results([candidate], "BULLISH", "PARTIAL", "729/751 (97.1%)")
        self.assertIn("PARTIAL COVERAGE", output.getvalue())
        self.assertIn("ABC", output.getvalue())

    def test_market_regime_fails_closed_for_short_benchmark(self):
        frame = pd.DataFrame({"Close": np.linspace(100, 120, 100)})
        self.assertEqual(market_regime_from_history(frame), "UNKNOWN")

    def test_market_regime_returns_known_label_for_long_benchmark(self):
        frame = pd.DataFrame({"Close": np.linspace(100, 180, 250)})
        self.assertEqual(market_regime_from_history(frame), "BULLISH")

    def test_acquire_lock_reclaims_lock_owned_by_dead_process(self):
        with TemporaryDirectory() as directory:
            lock_path = Path(directory) / "runner.lock"
            lock_path.write_text(json.dumps({"pid": 424242}), encoding="utf-8")
            with (
                patch.object(radar, "EOD_DIR", Path(directory)),
                patch.object(radar, "LOCK_FILE", lock_path),
                patch.object(radar.os, "kill", side_effect=ProcessLookupError),
            ):
                radar.acquire_lock()
            saved = json.loads(lock_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["pid"], radar.os.getpid())

    def test_acquire_lock_preserves_lock_owned_by_live_process(self):
        with TemporaryDirectory() as directory:
            lock_path = Path(directory) / "runner.lock"
            lock_path.write_text(json.dumps({"pid": 424242}), encoding="utf-8")
            with (
                patch.object(radar, "EOD_DIR", Path(directory)),
                patch.object(radar, "LOCK_FILE", lock_path),
                patch.object(radar.os, "kill", return_value=None),
            ):
                with self.assertRaisesRegex(RuntimeError, "already appears to be active"):
                    radar.acquire_lock()
            saved = json.loads(lock_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["pid"], 424242)

    def test_write_status_retries_transient_windows_permission_error(self):
        with TemporaryDirectory() as directory:
            status_path = Path(directory) / "status.json"
            real_replace = radar.os.replace
            attempts = {"count": 0}

            def flaky_replace(source, destination):
                attempts["count"] += 1
                if attempts["count"] < 3:
                    raise PermissionError(5, "Access is denied", str(destination))
                return real_replace(source, destination)

            with (
                patch.object(radar, "EOD_DIR", Path(directory)),
                patch.object(radar, "STATUS_FILE", status_path),
                patch.object(radar.os, "replace", side_effect=flaky_replace),
                patch.object(radar.time, "sleep"),
            ):
                result = radar.write_status(state="RUNNING", processed=64)

            self.assertEqual(attempts["count"], 3)
            self.assertEqual(result["processed"], 64)
            saved = json.loads(status_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["state"], "RUNNING")
            self.assertEqual(saved["processed"], 64)

    def test_write_status_lock_failure_does_not_abort_scan(self):
        with TemporaryDirectory() as directory:
            status_path = Path(directory) / "status.json"
            with (
                patch.object(radar, "EOD_DIR", Path(directory)),
                patch.object(radar, "STATUS_FILE", status_path),
                patch.object(
                    radar.os, "replace",
                    side_effect=PermissionError(5, "Access is denied", str(status_path)),
                ),
                patch.object(radar.time, "sleep"),
            ):
                result = radar.write_status(state="RUNNING", processed=65)

            self.assertEqual(result["state"], "RUNNING")
            self.assertEqual(result["processed"], 65)
            self.assertFalse(status_path.exists())
            self.assertEqual(list(Path(directory).glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
