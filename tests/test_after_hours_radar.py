import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from run_after_hours_radar import latest_completed_as_of, market_regime_from_history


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

    def test_market_regime_fails_closed_for_short_benchmark(self):
        frame = pd.DataFrame({"Close": np.linspace(100, 120, 100)})
        self.assertEqual(market_regime_from_history(frame), "UNKNOWN")

    def test_market_regime_returns_known_label_for_long_benchmark(self):
        frame = pd.DataFrame({"Close": np.linspace(100, 180, 250)})
        self.assertEqual(market_regime_from_history(frame), "BULLISH")


if __name__ == "__main__":
    unittest.main()
