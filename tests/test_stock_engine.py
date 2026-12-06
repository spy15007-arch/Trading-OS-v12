from datetime import datetime
from zoneinfo import ZoneInfo
import unittest

import numpy as np
import pandas as pd

from scanner.stock_engine import inspect_stock, inspect_universe, normalize_ohlcv

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 7, 15, 20, tzinfo=IST)


def history(n=250, last_change_pct=0.0, last_volume=500000):
    index = pd.bdate_range(end="2026-12-07", periods=n)
    close = np.linspace(100, 120, n)
    opening = close * 0.998
    high = close * 1.01
    low = close * 0.99
    volume = np.full(n, 500000.0)
    prev = close[-2]
    close[-1] = prev * (1 + last_change_pct / 100)
    opening[-1] = prev
    high[-1] = max(opening[-1], close[-1]) * 1.02
    low[-1] = min(opening[-1], close[-1]) * 0.98
    volume[-1] = last_volume
    return pd.DataFrame({"Open": opening, "High": high, "Low": low, "Close": close, "Volume": volume}, index=index)


class StockEngineTests(unittest.TestCase):
    def test_normalizer_discards_malformed_ohlc_rows(self):
        frame = history()
        frame.iloc[-1, frame.columns.get_loc("High")] = 1
        cleaned = normalize_ohlcv(frame)
        self.assertIsNotNone(cleaned)
        self.assertNotEqual(cleaned.index[-1], frame.index[-1])

    def test_detects_5_to_10_percent_momentum_event_without_calling_it_a_buy_signal(self):
        result = inspect_stock("ABC.NS", history(last_change_pct=7), as_of=NOW)
        self.assertTrue(result["valid"])
        self.assertTrue(any(item["code"] == "MOMENTUM_UP_5_TO_10" for item in result["alerts"]))
        self.assertFalse(result["suppress_candidate"])

    def test_extreme_19_percent_move_is_flagged_and_candidate_suppressed(self):
        result = inspect_stock("XYZ.NS", history(last_change_pct=19.5), as_of=NOW)
        self.assertTrue(result["suppress_candidate"])
        alert = next(item for item in result["alerts"] if item["code"] == "EXTREME_UP_MOVE")
        self.assertEqual(alert["severity"], "CRITICAL")
        self.assertIn("DO NOT CHASE", alert["headline"])

    def test_large_downside_shock_also_suppresses_fresh_long_candidate(self):
        result = inspect_stock("DOWN.NS", history(last_change_pct=-10.5), as_of=NOW)
        self.assertTrue(result["suppress_candidate"])
        self.assertTrue(any(item["code"] == "HIGH_DOWN_MOVE" for item in result["alerts"]))

    def test_detects_possible_liquidity_sweep_without_claiming_manipulation(self):
        frame = history()
        previous_resistance = float(frame["High"].iloc[-21:-1].max())
        frame.iloc[-1, frame.columns.get_loc("High")] = previous_resistance * 1.01
        frame.iloc[-1, frame.columns.get_loc("Open")] = previous_resistance * 1.003
        frame.iloc[-1, frame.columns.get_loc("Close")] = previous_resistance * 0.995
        frame.iloc[-1, frame.columns.get_loc("Low")] = previous_resistance * 0.9945
        frame.iloc[-1, frame.columns.get_loc("Volume")] = 800000
        result = inspect_stock("SWEEP.NS", frame, as_of=NOW)
        self.assertTrue(result["suppress_candidate"])
        alert = next(item for item in result["alerts"] if item["code"] == "POSSIBLE_LIQUIDITY_SWEEP")
        self.assertIn("not evidence of manipulation", alert["note"])

    def test_rejects_stale_history(self):
        frame = history()
        result = inspect_stock("STALE.NS", frame, as_of=datetime(2026, 12, 20, 12, tzinfo=IST))
        self.assertFalse(result["valid"])
        self.assertTrue(result["reason"].startswith("STALE_DAILY_HISTORY"))

    def test_same_day_daily_bar_is_marked_provisional_before_market_close(self):
        result = inspect_stock("PROV.NS", history(), as_of=NOW)
        self.assertTrue(result["valid"])
        self.assertTrue(result["provisional"])

    def test_low_average_turnover_suppresses_candidate_and_warns(self):
        frame = history()
        frame.iloc[-21:-1, frame.columns.get_loc("Volume")] = 100
        result = inspect_stock("THIN.NS", frame, as_of=NOW)
        self.assertTrue(result["suppress_candidate"])
        self.assertTrue(any(item["code"] == "LOW_AVERAGE_TURNOVER" for item in result["alerts"]))

    def test_universe_inspection_returns_diagnostics_and_ranked_alerts(self):
        histories = {
            "ABC.NS": history(last_change_pct=19.5),
            "GOOD.NS": history(last_change_pct=6),
        }
        diagnostics, alerts = inspect_universe(histories, as_of=NOW)
        self.assertEqual(len(diagnostics), 2)
        self.assertEqual(alerts[0]["severity"], "CRITICAL")

    def test_detects_unusual_volume_expansion(self):
        result = inspect_stock("VOL.NS", history(last_volume=1800000), as_of=NOW)
        self.assertTrue(any(item["code"] == "UNUSUAL_VOLUME" for item in result["alerts"]))

    def test_rejects_naive_evaluation_time(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            inspect_stock("ABC", history(), as_of=datetime(2026, 12, 7))


if __name__ == "__main__":
    unittest.main()
