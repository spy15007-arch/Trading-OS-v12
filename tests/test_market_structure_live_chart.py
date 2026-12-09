import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from market_structure.live_chart import read_live_index_candles

IST = ZoneInfo("Asia/Kolkata")
DAY = date(2026, 12, 9)


class LiveIndexChartTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "index_2026-12-09_5m.csv"
        pd.DataFrame([
            {
                "symbol": "NIFTY", "token": "99926000",
                "timestamp": "2026-12-09T09:15:00+05:30",
                "open": 26000, "high": 26020, "low": 25990, "close": 26010,
                "volume": 1000, "last_tick_ist": "2026-12-09T09:19:50+05:30",
            },
            {
                "symbol": "BANKNIFTY", "token": "99926009",
                "timestamp": "2026-12-09T09:15:00+05:30",
                "open": 60000, "high": 60020, "low": 59990, "close": 60010,
                "volume": 2000, "last_tick_ist": "2026-12-09T09:19:50+05:30",
            },
            {
                "symbol": "NIFTY", "token": "99926000",
                "timestamp": "2026-12-09T09:20:00+05:30",
                "open": 26010, "high": 26030, "low": 26000, "close": 26020,
                "volume": 500, "last_tick_ist": "2026-12-09T09:24:50+05:30",
            },
        ]).to_csv(self.path, index=False)

    def test_reads_only_requested_index_and_completed_candles(self):
        frame, health = read_live_index_candles(
            self.path, "NIFTY", DAY, datetime(2026, 12, 9, 9, 25, tzinfo=IST),
            expected_token="99926000",
        )
        self.assertEqual(len(frame), 2)
        self.assertEqual(list(frame.columns), ["Open", "High", "Low", "Close", "Volume"])
        self.assertEqual(health["status"], "FRESH")
        self.assertEqual(health["completed_candles"], 2)

    def test_excludes_unfinished_current_bucket_but_uses_it_for_feed_freshness(self):
        frame, health = read_live_index_candles(
            self.path, "NIFTY", DAY, datetime(2026, 12, 9, 9, 24, 55, tzinfo=IST)
        )
        self.assertEqual(len(frame), 1)
        self.assertEqual(health["status"], "FRESH")
        self.assertLessEqual(health["last_tick_age_seconds"], 5)

    def test_reports_old_last_tick_as_stale_without_hiding_history(self):
        frame, health = read_live_index_candles(
            self.path, "NIFTY", DAY, datetime(2026, 12, 9, 12, 0, tzinfo=IST)
        )
        self.assertEqual(len(frame), 2)
        self.assertEqual(health["status"], "STALE")

    def test_rejects_vix_and_missing_file(self):
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            read_live_index_candles(self.path, "INDIA VIX", DAY, datetime(2026, 12, 9, 9, 25, tzinfo=IST))
        with self.assertRaises(FileNotFoundError):
            read_live_index_candles(Path(self.folder.name) / "missing.csv", "NIFTY", DAY, datetime(2026, 12, 9, 9, 25, tzinfo=IST))

    def test_rejects_candle_token_that_does_not_match_instrument_master(self):
        with self.assertRaisesRegex(ValueError, "does not match"):
            read_live_index_candles(
                self.path, "NIFTY", DAY,
                datetime(2026, 12, 9, 9, 25, tzinfo=IST),
                expected_token="99926000",
            )

    def test_rejects_non_numeric_expected_token(self):
        with self.assertRaisesRegex(ValueError, "must be numeric"):
            read_live_index_candles(
                self.path, "NIFTY", DAY,
                datetime(2026, 12, 9, 9, 25, tzinfo=IST),
                expected_token="NIFTY",
            )

    def test_rejects_timezone_naive_source_timestamps(self):
        frame = pd.read_csv(self.path)
        frame.loc[0, "timestamp"] = "2026-12-09T09:15:00"
        frame.to_csv(self.path, index=False)
        with self.assertRaisesRegex(ValueError, "explicit timezone"):
            read_live_index_candles(self.path, "NIFTY", DAY, datetime(2026, 12, 9, 9, 25, tzinfo=IST))

    def test_rejects_duplicate_forming_bucket_before_chart_filtering(self):
        frame = pd.read_csv(self.path)
        duplicate = frame.iloc[[0]].copy()
        duplicate["last_tick_ist"] = "2026-12-09T09:24:55+05:30"
        duplicate["timestamp"] = "2026-12-09T09:20:00+05:30"
        frame = pd.concat([frame, duplicate], ignore_index=True)
        frame.to_csv(self.path, index=False)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            read_live_index_candles(self.path, "NIFTY", DAY, datetime(2026, 12, 9, 9, 24, 55, tzinfo=IST))

    def test_rejects_invalid_ohlc(self):
        frame = pd.read_csv(self.path)
        frame.loc[0, "high"] = 25900
        frame.to_csv(self.path, index=False)
        with self.assertRaisesRegex(ValueError, "invalid OHLC"):
            read_live_index_candles(self.path, "NIFTY", DAY, datetime(2026, 12, 9, 9, 25, tzinfo=IST))


if __name__ == "__main__":
    unittest.main()
