import unittest
from datetime import date, datetime
from tempfile import TemporaryDirectory
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from market_structure.engine import (
    _channels, _cluster_zones, _consolidation_ranges, _fibonacci_levels, _annotate_zone_states, _trendlines, _zone_reaction_markers, _zone_role_reversals, build_daily_market_map,
    calculate_cpr, save_daily_market_map, _normalise_frame,
)


IST = ZoneInfo("Asia/Kolkata")


def daily_frame():
    idx = pd.date_range("2026-11-16", periods=15, freq="B", tz=IST)
    close = [100, 102, 101, 104, 103, 105, 104, 107, 106, 108, 107, 110, 109, 111, 110]
    return pd.DataFrame({
        "Open": close, "High": [x + 2 for x in close],
        "Low": [x - 2 for x in close], "Close": close, "Volume": 1000,
    }, index=idx)


class MarketStructureTests(unittest.TestCase):

    def test_normalizer_rejects_duplicate_candle_timestamps_before_ohlc_filtering(self):
        stamp = pd.Timestamp("2026-12-08 09:15", tz=IST)
        frame = pd.DataFrame(
            {"High": [101.0, 98.0], "Low": [99.0, 99.0], "Close": [100.0, 99.5]},
            index=pd.DatetimeIndex([stamp, stamp]),
        )
        with self.assertRaisesRegex(ValueError, "Duplicate market-structure candle timestamps"):
            _normalise_frame(frame)

    def test_swing_points_include_right_side_confirmation_timestamp(self):
        index = pd.date_range("2026-12-01", periods=7, freq="D", tz=IST)
        frame = pd.DataFrame({
            "High": [10, 11, 15, 12, 11, 10, 9],
            "Low": [8, 7, 9, 8, 6, 7, 8],
            "Close": [9, 10, 12, 10, 8, 9, 9],
        }, index=index)
        from market_structure.engine import _swing_points
        points = _swing_points(frame, "1d", window=2)
        self.assertTrue(points)
        for point in points:
            self.assertEqual(
                pd.Timestamp(point["confirmation_time"]),
                pd.Timestamp(point["time"]) + pd.Timedelta(days=2),
            )

    def test_fibonacci_uses_absolute_time_order_for_mixed_timezone_offsets(self):
        points = [
            {"timeframe": "1d", "kind": "SUPPORT", "time": "2026-12-01T09:15:00+05:30", "price": 90.0},
            {"timeframe": "1d", "kind": "RESISTANCE", "time": "2026-12-01T04:00:00+00:00", "price": 100.0},
            {"timeframe": "1d", "kind": "SUPPORT", "time": "2026-12-01T10:00:00+05:30", "price": 95.0},
        ]
        result = _fibonacci_levels(points)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["direction"], "DOWN")
        self.assertEqual(result[0]["swing_high"]["price"], 100.0)
        self.assertEqual(result[0]["swing_low"]["price"], 95.0)
        self.assertEqual(result[0]["swing_low"]["time"], "2026-12-01T10:00:00+05:30")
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
        extremes = result["historical_extremes"]
        self.assertEqual(extremes["status"], "INSUFFICIENT_HISTORY")
        self.assertIsNone(extremes["ath"])
        self.assertIsNone(extremes["atl"])
        self.assertEqual(extremes["observed_high"], float(daily["High"].max()))
        self.assertEqual(extremes["observed_low"], float(daily["Low"].min()))
        self.assertIn("not verified listing-to-date", extremes["note"])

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

    def test_consolidation_detector_marks_only_compressed_ranges_as_candidates(self):
        index = pd.date_range("2026-12-01 09:15", periods=20, freq="5min", tz=IST)
        highs = [100.5] * 10 + [110.0] * 10
        lows = [99.5] * 10 + [90.0] * 10
        closes = [100.0] * 20
        frame = pd.DataFrame({
            "Open": closes, "High": highs, "Low": lows,
            "Close": closes, "Volume": [100] * 20,
        }, index=index)
        result = _consolidation_ranges({"5m": frame})
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["timeframe"], "5m")
        self.assertEqual(result[0]["status"], "CONSOLIDATION_CANDIDATE")
        self.assertEqual(result[0]["low"], 99.5)
        self.assertEqual(result[0]["high"], 100.5)
        self.assertIn("not a breakout signal", result[0]["basis"])


    def test_merged_consolidation_candidate_counts_unique_bars(self):
        index = pd.date_range("2026-12-08 09:15", periods=15, freq="5min", tz=IST)
        frame = pd.DataFrame({
            "Open": [100.0] * 15,
            "High": [100.5] * 15,
            "Low": [99.5] * 15,
            "Close": [100.0] * 15,
            "Volume": [100] * 15,
        }, index=index)
        result = _consolidation_ranges({"5m": frame}, window=10, stride=5)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["bars"], 15)
        self.assertEqual(result[0]["start_time"], index[0].isoformat())
        self.assertEqual(result[0]["end_time"], index[-1].isoformat())

    def test_consolidation_merge_recalculates_width_using_combined_window_median(self):
        index = pd.date_range("2026-12-08 09:15", periods=15, freq="5min", tz=IST)
        closes = [100.0] * 10 + [100.8] * 5
        frame = pd.DataFrame({
            "Open": closes,
            "High": [100.2] * 10 + [100.8] * 5,
            "Low": [99.8] * 10 + [100.4] * 5,
            "Close": closes,
            "Volume": [100] * 15,
        }, index=index)
        result = _consolidation_ranges({"5m": frame}, window=10, stride=5)
        self.assertEqual(len(result), 1)
        merged = result[0]
        combined = frame.loc[index[0]:index[-1]]
        expected_width = (
            float(combined["High"].max()) - float(combined["Low"].min())
        ) / float(combined["Close"].median())
        self.assertAlmostEqual(merged["width_pct"], round(expected_width, 6))
        self.assertEqual(merged["bars"], 15)

    def test_resistance_breakout_requires_completed_retest_for_role_reversal(self):
        index = pd.date_range("2026-12-08 09:15", periods=5, freq="5min", tz=IST)
        frame = pd.DataFrame({
            "Open": [99, 99, 101, 100, 101], "High": [100, 100, 102, 101, 102],
            "Low": [98, 98, 100, 99.9, 100], "Close": [99, 99, 101, 100.5, 101],
        }, index=index)
        zone = {"kind": "RESISTANCE", "low": 99.5, "high": 100.0,
                "last_touch_time": index[0].isoformat()}
        events = _zone_role_reversals({"5m": frame}, [zone])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["status"], "CONFIRMED_ROLE_REVERSAL")
        self.assertEqual(events[0]["new_role"], "SUPPORT")
        self.assertEqual(events[0]["retest_time"], index[3].isoformat())

    def test_breakout_on_first_bar_after_zone_touch_is_detected(self):
        index = pd.date_range("2026-12-08 09:15", periods=2, freq="5min", tz=IST)
        frame = pd.DataFrame({
            "Open": [99, 101], "High": [100, 103],
            "Low": [98, 100.5], "Close": [99, 102],
        }, index=index)
        zone = {"kind": "RESISTANCE", "low": 99.5, "high": 100.0,
                "last_touch_time": index[0].isoformat()}
        events = _zone_role_reversals({"5m": frame}, [zone])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["status"], "BREAKOUT_AWAITING_RETEST")
        self.assertEqual(events[0]["break_time"], index[1].isoformat())


    def test_zone_reaction_markers_require_completed_rejection_and_keep_latest(self):
        index = pd.date_range("2026-12-08 09:15", periods=4, freq="5min", tz=IST)
        frame = pd.DataFrame({
            "Open": [101, 101, 100, 101],
            "High": [102, 101.5, 102, 103],
            "Low": [100, 99.5, 99.2, 101],
            "Close": [101, 100.5, 100.8, 102],
        }, index=index)
        support = {
            "kind": "SUPPORT", "low": 99.0, "high": 100.0,
            "last_touch_time": index[0].isoformat(),
        }
        markers = _zone_reaction_markers({"5m": frame}, [support])
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["direction"], "BULLISH_REJECTION")
        self.assertEqual(markers[0]["status"], "REACTION_CANDIDATE")
        self.assertEqual(markers[0]["time"], index[2].isoformat())

    def test_resistance_reaction_requires_close_below_zone(self):
        index = pd.date_range("2026-12-08 09:15", periods=3, freq="5min", tz=IST)
        frame = pd.DataFrame({
            "Open": [109, 110, 111], "High": [109.5, 110.8, 112],
            "Low": [108, 109.5, 110.5], "Close": [109, 109.7, 111],
        }, index=index)
        resistance = {
            "kind": "RESISTANCE", "low": 110.0, "high": 111.0,
            "last_touch_time": index[0].isoformat(),
        }
        markers = _zone_reaction_markers({"5m": frame}, [resistance])
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["direction"], "BEARISH_REJECTION")
        self.assertEqual(markers[0]["time"], index[1].isoformat())

    def test_breakout_without_retest_remains_unconfirmed(self):
        index = pd.date_range("2026-12-08 09:15", periods=3, freq="5min", tz=IST)
        frame = pd.DataFrame({
            "Open": [99, 99, 101], "High": [100, 100, 103],
            "Low": [98, 98, 101], "Close": [99, 99, 102],
        }, index=index)
        zone = {"kind": "RESISTANCE", "low": 99.5, "high": 100.0,
                "last_touch_time": index[0].isoformat()}
        events = _zone_role_reversals({"5m": frame}, [zone])
        self.assertEqual(events[0]["status"], "BREAKOUT_AWAITING_RETEST")
        self.assertIsNone(events[0]["retest_time"])

    def test_fibonacci_requires_ordered_opposite_swing_anchors(self):
        points = [
            {"kind": "SUPPORT", "price": 100.0, "time": pd.Timestamp("2026-12-01", tz=IST), "timeframe": "1d"},
            {"kind": "RESISTANCE", "price": 120.0, "time": pd.Timestamp("2026-12-04", tz=IST), "timeframe": "1d"},
        ]
        result = _fibonacci_levels(points)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["direction"], "UP")
        levels = {item["ratio"]: item["price"] for item in result[0]["retracements"]}
        self.assertEqual(levels[0.5], 110.0)
        self.assertEqual(levels[0.618], 107.64)
        extensions = {item["ratio"]: item["price"] for item in result[0]["extensions"]}
        self.assertEqual(extensions[1.272], 125.44)
        self.assertEqual(extensions[1.618], 132.36)
        self.assertEqual(extensions[2.0], 140.0)

    def test_fibonacci_does_not_invent_levels_without_opposite_swings(self):
        points = [
            {"kind": "SUPPORT", "price": 100.0, "time": pd.Timestamp("2026-12-01", tz=IST), "timeframe": "1d"},
            {"kind": "SUPPORT", "price": 102.0, "time": pd.Timestamp("2026-12-04", tz=IST), "timeframe": "1d"},
        ]
        self.assertEqual(_fibonacci_levels(points), [])

    def test_channel_is_only_a_candidate_when_boundaries_are_parallel(self):
        points = [
            {"kind": "SUPPORT", "price": 100, "time": pd.Timestamp("2026-12-01", tz=IST), "timeframe": "1d"},
            {"kind": "SUPPORT", "price": 110, "time": pd.Timestamp("2026-12-11", tz=IST), "timeframe": "1d"},
            {"kind": "SUPPORT", "price": 120, "time": pd.Timestamp("2026-12-21", tz=IST), "timeframe": "1d"},
            {"kind": "RESISTANCE", "price": 120, "time": pd.Timestamp("2026-12-01", tz=IST), "timeframe": "1d"},
            {"kind": "RESISTANCE", "price": 130, "time": pd.Timestamp("2026-12-11", tz=IST), "timeframe": "1d"},
            {"kind": "RESISTANCE", "price": 140, "time": pd.Timestamp("2026-12-21", tz=IST), "timeframe": "1d"},
        ]
        lines = _trendlines(points)
        self.assertTrue(all(line["status"] == "CONFIRMED_THREE_TOUCH" for line in lines))
        channels = _channels(lines)
        self.assertEqual(len(channels), 1)
        self.assertEqual(channels[0]["direction"], "ASCENDING")
        self.assertEqual(channels[0]["status"], "CONFIRMED_PARALLEL_CHANNEL")



    def test_zone_exposes_confirmed_role_reversal_and_reaction_evidence(self):
        zones = [{
            "kind": "SUPPORT", "low": 99.0, "high": 100.0,
            "status": "ACTIVE", "touches": 3,
        }]
        reversals = [{
            "zone_index": 0, "timeframe": "1h",
            "status": "CONFIRMED_ROLE_REVERSAL",
            "new_role": "RESISTANCE",
            "break_time": "2026-12-08T10:00:00+05:30",
            "retest_time": "2026-12-08T11:00:00+05:30",
            "basis": "completed breakout and retest",
        }]
        reactions = [{
            "zone_index": 0, "timeframe": "5m",
            "time": "2026-12-08T11:05:00+05:30",
        }]
        _annotate_zone_states(zones, reversals, reactions)
        self.assertEqual(zones[0]["status"], "ROLE_REVERSED")
        self.assertEqual(zones[0]["current_role"], "RESISTANCE")
        self.assertEqual(zones[0]["role_reversal_status"], "CONFIRMED_ROLE_REVERSAL")
        self.assertEqual(zones[0]["role_reversal_timeframe"], "1h")
        self.assertEqual(zones[0]["reaction_count"], 1)
        self.assertEqual(zones[0]["touches"], 3)

    def test_zone_keeps_original_role_while_breakout_awaits_retest(self):
        zones = [{"kind": "RESISTANCE", "status": "ACTIVE"}]
        reversals = [{
            "zone_index": 0, "timeframe": "15m",
            "status": "BREAKOUT_AWAITING_RETEST",
            "new_role": "SUPPORT",
            "break_time": "2026-12-08T10:00:00+05:30",
            "retest_time": None,
        }]
        _annotate_zone_states(zones, reversals, [])
        self.assertEqual(zones[0]["status"], "BREAKOUT_AWAITING_RETEST")
        self.assertEqual(zones[0]["current_role"], "RESISTANCE")
        self.assertEqual(zones[0]["role_reversal_status"], "BREAKOUT_AWAITING_RETEST")

    def test_trendline_is_invalidated_by_completed_close_through_support(self):
        index = pd.date_range("2026-12-01", periods=4, freq="10D", tz=IST)
        points = [
            {"kind": "SUPPORT", "price": price, "time": stamp, "timeframe": "1d"}
            for price, stamp in zip([100, 110, 120], index[:3])
        ]
        frame = pd.DataFrame({
            "Open": [101, 111, 121, 100],
            "High": [103, 113, 123, 102],
            "Low": [99, 109, 119, 98],
            "Close": [101, 111, 121, 100],
        }, index=index)
        lines = _trendlines(points, {"1d": frame})
        support = next(line for line in lines if line["role"] == "SUPPORT")
        self.assertEqual(support["confirmed_swings"], 3)
        self.assertEqual(support["anchor_1"]["time"], index[0].isoformat())
        self.assertEqual(support["anchor_2"]["time"], index[2].isoformat())
        self.assertEqual(support["status"], "INVALIDATED")
        self.assertEqual(support["violation_count"], 1)
        self.assertEqual(support["first_violation_time"], index[3].isoformat())

    def test_three_touch_trendline_remains_confirmed_without_close_violation(self):
        index = pd.date_range("2026-12-01", periods=4, freq="10D", tz=IST)
        points = [
            {"kind": "SUPPORT", "price": price, "time": stamp, "timeframe": "1d"}
            for price, stamp in zip([100, 110, 120], index[:3])
        ]
        frame = pd.DataFrame({
            "Open": [101, 111, 121, 131],
            "High": [103, 113, 123, 133],
            "Low": [99, 109, 119, 129],
            "Close": [101, 111, 121, 131],
        }, index=index)
        lines = _trendlines(points, {"1d": frame})
        support = next(line for line in lines if line["role"] == "SUPPORT")
        self.assertEqual(support["status"], "CONFIRMED_THREE_TOUCH")
        self.assertEqual(support["confirmed_swings"], 3)
        self.assertEqual(support["anchor_1"]["time"], index[0].isoformat())
        self.assertEqual(support["anchor_2"]["time"], index[2].isoformat())
        self.assertEqual(support["violation_count"], 0)

    def test_single_timeframe_repeated_swings_are_not_strong_confluence(self):
        points = [
            {"kind": "SUPPORT", "price": 100.0, "timeframe": "5m"},
            {"kind": "SUPPORT", "price": 100.05, "timeframe": "5m"},
            {"kind": "SUPPORT", "price": 99.98, "timeframe": "5m"},
        ]
        zones = _cluster_zones(points, 0.0015)
        self.assertEqual(len(zones), 1)
        self.assertNotEqual(zones[0]["evidence_label"], "strong confluence")

    def test_multi_timeframe_zone_can_reach_strong_confluence(self):
        points = [
            {"kind": "SUPPORT", "price": 100.0, "timeframe": "1d"},
            {"kind": "SUPPORT", "price": 100.04, "timeframe": "4h"},
            {"kind": "SUPPORT", "price": 99.97, "timeframe": "1h"},
        ]
        zones = _cluster_zones(points, 0.0015)
        self.assertEqual(len(zones), 1)
        self.assertEqual(zones[0]["evidence_label"], "strong confluence")


if __name__ == "__main__":
    unittest.main()


def _channel_test_line(role, kind, start_price, end_price, slope, start, end):
    return {
        "timeframe": "1d",
        "role": role,
        "kind": kind,
        "slope_per_day": slope,
        "anchor_1": {"time": start.isoformat(), "price": start_price},
        "anchor_2": {"time": end.isoformat(), "price": end_price},
        "status": "CONFIRMED_THREE_TOUCH",
    }


def test_channel_rejects_boundaries_that_diverge_materially():
    start = pd.Timestamp("2026-12-01", tz=IST)
    end = start + pd.Timedelta(days=20)
    lower = _channel_test_line("SUPPORT", "ASCENDING", 100, 120, 1.0, start, end)
    upper = _channel_test_line("RESISTANCE", "ASCENDING", 120, 146, 1.3, start, end)
    assert _channels([lower, upper]) == []


def test_channel_accepts_boundaries_with_stable_width():
    start = pd.Timestamp("2026-12-01", tz=IST)
    end = start + pd.Timedelta(days=20)
    lower = _channel_test_line("SUPPORT", "ASCENDING", 100, 120, 1.0, start, end)
    upper = _channel_test_line("RESISTANCE", "ASCENDING", 120, 140.4, 1.02, start, end)
    channels = _channels([lower, upper])
    assert len(channels) == 1
    assert channels[0]["status"] == "CONFIRMED_PARALLEL_CHANNEL"


def test_channel_rejects_opposite_direction_boundaries():
    start = pd.Timestamp("2026-12-01", tz=IST)
    end = start + pd.Timedelta(days=20)
    lower = _channel_test_line("SUPPORT", "ASCENDING", 100, 120, 1.0, start, end)
    upper = _channel_test_line("RESISTANCE", "DESCENDING", 140, 120, -1.0, start, end)
    assert _channels([lower, upper]) == []
