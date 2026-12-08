import unittest
from datetime import date, datetime
from tempfile import TemporaryDirectory
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from market_structure.engine import build_daily_market_map, calculate_cpr, save_daily_market_map


IST = ZoneInfo("Asia/Kolkata")


def daily_frame():
    idx = pd.date_range("2026-11-16", periods=15, freq="B", tz=IST)
    close = [100, 102, 101, 104, 103, 105, 104, 107, 106, 108, 107, 110, 109, 111, 110]
    return pd.DataFrame({
        "Open": close, "High": [x + 2 for x in close],
        "Low": [x - 2 for x in close], "Close": close, "Volume": 1000,
    }, index=idx)


class MarketStructureTests(unittest.TestCase):
    def test_cpr_uses_previous_completed_session_ohlc(self):
        result = calculate_cpr(110, 100, 106)
        self.assertAlmostEqual(result["pivot"], 105.333333, places=4)
        self.assertLessEqual(result["bc"], result["tc"])

    def test_map_is_locked_and_contains_previous_day_week_and_cpr(self):
        daily = daily_frame()
        frames = {"1d": daily}
        result = build_daily_market_map(
            frames, date(2026, 12, 8),
            datetime(2026, 12, 8, 9, 0, tzinfo=IST),
        )
        self.assertTrue(result["locked_for_session"])
        self.assertEqual(result["session_date"], "2026-12-08")
        self.assertIn("pdh", result["previous_session"])
        self.assertIn("pwl", result["previous_week"])
        self.assertIn("pivot", result["cpr"])

    def test_rejects_generation_at_or_after_915(self):
        with self.assertRaisesRegex(ValueError, "before 09:15"):
            build_daily_market_map(
                {"1d": daily_frame()}, date(2026, 12, 8),
                datetime(2026, 12, 8, 9, 15, tzinfo=IST),
            )

    def test_excludes_current_session_candles_from_fixed_map(self):
        daily = daily_frame()
        current = pd.DataFrame(
            {"High": [999], "Low": [1], "Close": [500]},
            index=pd.DatetimeIndex([pd.Timestamp("2026-12-08 09:00", tz=IST)]),
        )
        result = build_daily_market_map(
            {"1d": pd.concat([daily, current])}, date(2026, 12, 8),
            datetime(2026, 12, 8, 9, 0, tzinfo=IST),
        )
        self.assertNotEqual(result["previous_session"]["high"], 999)

    def test_same_session_snapshot_cannot_be_overwritten(self):
        daily = daily_frame()
        result = build_daily_market_map(
            {"1d": daily}, date(2026, 12, 8),
            datetime(2026, 12, 8, 9, 0, tzinfo=IST),
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "map.json"
            save_daily_market_map(result, path)
            with self.assertRaises(FileExistsError):
                save_daily_market_map(result, path)


if __name__ == "__main__":
    unittest.main()
