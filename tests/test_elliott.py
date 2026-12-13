import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from market_structure.elliott import analyse_elliott_candidates

IST = ZoneInfo("Asia/Kolkata")


def pivots(prices, kinds=None, timeframe="1d"):
    kinds = kinds or ["SUPPORT", "RESISTANCE"] * (len(prices) // 2 + 1)
    start = datetime(2026, 11, 1, 9, 15, tzinfo=IST)
    result = []
    for index, (price, kind) in enumerate(zip(prices, kinds)):
        stamp = start + timedelta(days=index * 3)
        result.append({
            "timeframe": timeframe,
            "kind": kind,
            "price": price,
            "time": stamp.isoformat(),
            "confirmation_time": (stamp + timedelta(days=2)).isoformat(),
        })
    return result


class ElliottCandidateTests(unittest.TestCase):
    def test_valid_bullish_impulse_is_rule_checked_and_confirmation_is_visible(self):
        points = pivots([100, 110, 104, 125, 115, 132])
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["status"], "CANDIDATE")
        candidate = result["candidates"][0]
        self.assertEqual(candidate["direction"], "BULLISH")
        self.assertEqual([p["wave_label"] for p in candidate["labels"]], ["0", "1", "2", "3", "4", "5"])
        self.assertGreater(candidate["confirmed_through"], candidate["end_time"])
        self.assertIn("wave 4 does not overlap wave 1 territory", candidate["rules_checked"])

    def test_valid_bearish_impulse_is_detected(self):
        points = pivots(
            [132, 122, 128, 107, 117, 100],
            ["RESISTANCE", "SUPPORT", "RESISTANCE", "SUPPORT", "RESISTANCE", "SUPPORT"],
        )
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["candidates"][0]["direction"], "BEARISH")

    def test_wave_two_may_not_pass_wave_one_origin(self):
        points = pivots([100, 110, 99, 125, 115, 132])
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["status"], "UNCLEAR")

    def test_wave_three_cannot_be_shortest_motive_wave(self):
        points = pivots([100, 110, 105, 112, 108, 130])
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["status"], "UNCLEAR")

    def test_wave_four_overlap_is_rejected(self):
        points = pivots([100, 110, 104, 125, 108, 132])
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["status"], "UNCLEAR")

    def test_incomplete_or_unconfirmed_pivots_return_unclear(self):
        points = pivots([100, 110, 104, 125, 115, 132])
        points[0].pop("confirmation_time")
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["status"], "UNCLEAR")

    def test_multiple_rule_valid_sequences_are_retained_as_alternates(self):
        first = pivots([100, 110, 104, 125, 115, 132])
        second = pivots([120, 130, 124, 145, 135, 152])
        # The second candidate starts with a support after the first sequence's
        # final resistance, preserving chronological alternation.
        start = datetime(2027, 1, 1, 9, 15, tzinfo=IST)
        for index, point in enumerate(second):
            stamp = start + timedelta(days=index * 3)
            point["time"] = stamp.isoformat()
            point["confirmation_time"] = (stamp + timedelta(days=2)).isoformat()
        combined = first + second
        result = analyse_elliott_candidates(combined, max_alternates=2)["timeframes"]["1d"]
        self.assertEqual(result["status"], "AMBIGUOUS_ALTERNATES")
        self.assertEqual(len(result["candidates"]), 2)


    def test_dual_pivot_on_same_candle_is_excluded_as_ambiguous(self):
        points = pivots([100, 110, 104, 125, 115, 132])
        points[1]["time"] = points[0]["time"]
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["status"], "UNCLEAR")


    def test_pivot_is_not_accepted_until_its_confirmation_time_is_later(self):
        points = pivots([100, 110, 104, 125, 115, 132])
        points[3]["confirmation_time"] = points[3]["time"]
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["status"], "UNCLEAR")

    def test_naive_pivot_timestamps_are_rejected(self):
        points = pivots([100, 110, 104, 125, 115, 132])
        points[0]["time"] = "2026-11-01T09:15:00"
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["status"], "UNCLEAR")

    def test_same_instant_with_different_timezone_offsets_is_still_ambiguous(self):
        points = pivots([100, 110, 104, 125, 115, 132])
        points[1]["time"] = "2026-11-01T03:45:00+00:00"
        result = analyse_elliott_candidates(points)["timeframes"]["1d"]
        self.assertEqual(result["status"], "UNCLEAR")

    def test_only_daily_four_hour_and_one_hour_are_considered(self):
        points = pivots([100, 110, 104, 125, 115, 132], timeframe="5m")
        result = analyse_elliott_candidates(points)
        self.assertNotIn("5m", result["timeframes"])
        self.assertEqual(result["timeframes"]["1h"]["status"], "UNCLEAR")


if __name__ == "__main__":
    unittest.main()
