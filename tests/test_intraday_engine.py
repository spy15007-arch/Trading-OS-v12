import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from scanner.live.intraday_engine import evaluate_intraday_stock, scan_intraday_universe

IST = ZoneInfo("Asia/Kolkata")
SCAN_TIME = datetime(2026, 12, 7, 10, 0, tzinfo=IST)


def make_candles(kind="breakout"):
    stamps = pd.date_range(
        "2026-12-07 09:15",
        periods=9,
        freq="5min",
        tz=IST,
    )
    rows = []
    closes = [99.2, 99.3, 99.35, 99.4, 99.45, 99.4, 99.55, 99.75, 100.8]
    for i, stamp in enumerate(stamps):
        close = closes[i]
        open_ = close - 0.05
        high = 100.0 if i < 6 else max(open_, close) + 0.12
        low = 98.5 if i < 6 else min(open_, close) - 0.12
        volume = 100
        if i == 8:
            open_, high, low, close, volume = 100.2, 101.0, 100.1, 100.8, 200
        rows.append({
            "symbol": "ABC.NS",
            "token": "123",
            "timestamp": stamp,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "tick_count": 3,
            "last_tick_ist": stamp + timedelta(minutes=4, seconds=50),
            "volume_quality": "CUMULATIVE_VOLUME_DELTA",
            "volume_quality": "CUMULATIVE_VOLUME_DELTA",
        })

    if kind == "prebreakout":
        rows[-1].update({
            "open": 99.65, "high": 99.95, "low": 99.55,
            "close": 99.8, "volume": 130,
        })
    elif kind == "sweep":
        rows[-1].update({
            "open": 100.2, "high": 100.8, "low": 99.7,
            "close": 99.8, "volume": 250,
        })
    elif kind == "five_percent":
        rows[-1].update({
            "open": 104.0, "high": 105.2, "low": 103.9,
            "close": 105.0, "volume": 250,
        })
    elif kind == "stale":
        rows[-1]["last_tick_ist"] = datetime(2026, 12, 7, 9, 56, tzinfo=IST)
    elif kind == "bad_or":
        rows = rows[2:]
    return pd.DataFrame(rows)


class IntradayEngineTests(unittest.TestCase):
    def test_detects_opening_range_breakout(self):
        candidate, reason, event = evaluate_intraday_stock(
            "ABC.NS", make_candles(), as_of=SCAN_TIME
        )
        self.assertIsNone(event)
        self.assertIsNotNone(candidate)
        self.assertEqual(reason, "OPENING_RANGE_BREAKOUT")
        self.assertGreater(candidate["score"], 70)
        self.assertGreater(candidate["price"], candidate["vwap"])

    def test_detects_prebreakout_near_opening_range_high(self):
        candidate, reason, _ = evaluate_intraday_stock(
            "ABC.NS", make_candles("prebreakout"), as_of=SCAN_TIME
        )
        self.assertIsNotNone(candidate)
        self.assertEqual(reason, "PRE-BREAKOUT")

    def test_five_to_ten_percent_move_is_watch_only(self):
        candidate, reason, event = evaluate_intraday_stock(
            "ABC.NS", make_candles("five_percent"), as_of=SCAN_TIME
        )
        self.assertIsNone(candidate)
        self.assertEqual(reason, "FIVE_TO_TEN_PERCENT_MOVE_WATCH_ONLY")
        self.assertEqual(event["code"], "FIVE_TO_TEN_PERCENT_MOVE")

    def test_possible_failed_breakout_is_anomaly_not_candidate(self):
        candidate, reason, event = evaluate_intraday_stock(
            "ABC.NS", make_candles("sweep"), as_of=SCAN_TIME
        )
        self.assertIsNone(candidate)
        self.assertEqual(reason, "POSSIBLE_LIQUIDITY_SWEEP")
        self.assertEqual(event["code"], "POSSIBLE_OPENING_RANGE_LIQUIDITY_SWEEP")
        self.assertIn("does not establish", event["note"])

    def test_stale_ticks_are_rejected(self):
        candidate, reason, _ = evaluate_intraday_stock(
            "ABC.NS", make_candles("stale"), as_of=SCAN_TIME
        )
        self.assertIsNone(candidate)
        self.assertEqual(reason, "STALE_LIVE_TICK")

    def test_incomplete_opening_range_is_rejected(self):
        candidate, reason, _ = evaluate_intraday_stock(
            "ABC.NS", make_candles("bad_or"), as_of=SCAN_TIME
        )
        self.assertIsNone(candidate)
        self.assertEqual(reason, "INCOMPLETE_OPENING_RANGE")

    def test_low_universe_coverage_suppresses_shortlist(self):
        candles = make_candles()
        candidates, diagnostics, summary = scan_intraday_universe(
            candles, expected_symbols=10, as_of=SCAN_TIME,
            minimum_coverage_pct=55,
        )
        self.assertEqual(summary["scan_status"], "INCOMPLETE")
        self.assertEqual(summary["coverage_pct"], 10.0)
        self.assertEqual(candidates, [])
        self.assertTrue(diagnostics)

    def test_partial_volume_baseline_is_rejected(self):
        frame = make_candles()
        frame.loc[frame.index[0], "volume_quality"] = "PARTIAL_FIRST_TICK_BASELINE"
        candidate, reason, _ = evaluate_intraday_stock(
            "ABC.NS", frame, as_of=SCAN_TIME
        )
        self.assertIsNone(candidate)
        self.assertEqual(reason, "PARTIAL_OR_RESET_VOLUME_BASELINE")

    def test_single_tick_opening_range_bar_is_rejected(self):
        frame = make_candles()
        frame.loc[frame.index[1], "tick_count"] = 1
        candidate, reason, _ = evaluate_intraday_stock(
            "ABC.NS", frame, as_of=SCAN_TIME
        )
        self.assertIsNone(candidate)
        self.assertEqual(reason, "THIN_OPENING_RANGE_TICK_HISTORY")

    def test_naive_evaluation_time_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            evaluate_intraday_stock(
                "ABC.NS", make_candles(),
                as_of=datetime(2026, 12, 7, 10, 0),
            )


if __name__ == "__main__":
    unittest.main()
