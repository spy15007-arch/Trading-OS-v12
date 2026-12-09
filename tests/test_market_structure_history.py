import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from market_structure.history import (
    AngelOneIndexHistoryClient,
    normalize_index_candles,
    _resample,
)

IST = ZoneInfo("Asia/Kolkata")


class FakeAPI:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.calls = []

    def getCandleData(self, params):
        self.calls.append(dict(params))
        return {"status": True, "data": self.rows}


def rows_for_day(day="2026-12-07", count=76, minutes=5):
    start = pd.Timestamp(f"{day} 09:15", tz=IST)
    rows = []
    for i in range(count):
        stamp = start + pd.Timedelta(minutes=i * minutes)
        price = 25000 + i
        rows.append([stamp.isoformat(), price, price + 2, price - 2, price + 1, 100])
    return rows


class IndexHistoryTests(unittest.TestCase):
    def test_normalize_preserves_ist_intraday_timestamps(self):
        frame = normalize_index_candles(rows_for_day(count=2))
        self.assertEqual(len(frame), 2)
        self.assertEqual(str(frame.index.tz), "Asia/Kolkata")
        self.assertEqual(frame.index[0], pd.Timestamp("2026-12-07 09:15", tz=IST))

    def test_normalize_rejects_invalid_ohlc_and_negative_volume(self):
        rows = [
            ["2026-12-07T09:15:00+05:30", 100, 99, 98, 101, 10],
            ["2026-12-07T09:20:00+05:30", 100, 105, 98, 102, -1],
            ["2026-12-07T09:25:00+05:30", 100, 105, 98, 102, 10],
        ]
        frame = normalize_index_candles(rows)
        self.assertEqual(len(frame), 1)
        self.assertEqual(frame.iloc[0]["Close"], 102)

    def test_rejects_vix_and_mismatched_exchange(self):
        api = FakeAPI()
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneIndexHistoryClient(api, cache_dir=folder)
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                client.fetch_timeframes("INDIA VIX", "NSE", "999", session_date=date(2026, 12, 8),
                    as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
            with self.assertRaisesRegex(ValueError, "exchange/token"):
                client.fetch_timeframes("SENSEX", "NSE", "999", session_date=date(2026, 12, 8),
                    as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
        self.assertEqual(api.calls, [])

    def test_requires_preopen_same_session_asof(self):
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneIndexHistoryClient(FakeAPI(), cache_dir=folder)
            with self.assertRaisesRegex(ValueError, "before 09:15"):
                client.fetch_timeframes("NIFTY", "NSE", "999", session_date=date(2026, 12, 8),
                    as_of=datetime(2026, 12, 8, 9, 15, tzinfo=IST))

    def test_requests_native_intervals_with_correct_exchange_and_token(self):
        api = FakeAPI(rows_for_day(count=2))
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneIndexHistoryClient(api, cache_dir=folder, sleep=lambda _: None)
            frames, sources = client.fetch_timeframes("SENSEX", "BSE", "12345",
                session_date=date(2026, 12, 8),
                as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
        self.assertEqual([call["interval"] for call in api.calls],
            ["ONE_DAY", "ONE_HOUR", "FIFTEEN_MINUTE", "FIVE_MINUTE"])
        self.assertTrue(all(call["exchange"] == "BSE" and call["symboltoken"] == "12345" for call in api.calls))
        self.assertEqual(sources["4h"], "DERIVED_FROM_1H")
        self.assertEqual(sources["20m"], "DERIVED_FROM_5M")
        self.assertEqual(set(frames), {"1d", "4h", "1h", "20m", "15m", "5m"})

    def test_four_hour_resampling_is_session_aligned_and_never_mixes_days(self):
        stamps = [
            pd.Timestamp(day, tz=IST) + pd.Timedelta(hours=9, minutes=15)
            + pd.Timedelta(hours=i)
            for day in ("2026-12-04", "2026-12-07")
            for i in range(4)
        ]
        frame = pd.DataFrame({
            "Open": [100, 101, 102, 103, 200, 201, 202, 203],
            "High": [101, 102, 103, 104, 201, 202, 203, 204],
            "Low": [99, 100, 101, 102, 199, 200, 201, 202],
            "Close": [100.5, 101.5, 102.5, 103.5, 200.5, 201.5, 202.5, 203.5],
            "Volume": [10] * 8,
        }, index=pd.DatetimeIndex(stamps))
        result = _resample(frame, "4h")
        self.assertEqual(
            list(result.index),
            [pd.Timestamp("2026-12-04 09:15", tz=IST),
             pd.Timestamp("2026-12-07 09:15", tz=IST)],
        )
        self.assertEqual(result["Open"].tolist(), [100, 200])
        self.assertEqual(result["High"].tolist(), [104, 204])
        self.assertEqual(result["Volume"].tolist(), [40, 40])

    def test_rate_pacing_is_at_least_one_point_five_seconds(self):
        now = [0.0]
        sleeps = []
        def monotonic():
            return now[0]
        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds
        api = FakeAPI(rows_for_day(count=2))
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneIndexHistoryClient(api, cache_dir=folder, sleep=sleep, monotonic=monotonic)
            client.fetch_timeframes("NIFTY", "NSE", "123", session_date=date(2026, 12, 8),
                as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
        self.assertEqual(len(api.calls), 4)
        self.assertTrue(all(value >= 1.5 for value in sleeps))

    def test_cached_history_avoids_repeat_requests(self):
        api = FakeAPI(rows_for_day(count=2))
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneIndexHistoryClient(api, cache_dir=folder, sleep=lambda _: None)
            kwargs = dict(session_date=date(2026, 12, 8), as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
            client.fetch_timeframes("NIFTY", "NSE", "123", **kwargs)
            first_count = len(api.calls)
            # Cached bars are through the prior calendar date.
            client.fetch_timeframes("NIFTY", "NSE", "123", **kwargs)
        self.assertEqual(first_count, 4)
        self.assertEqual(len(api.calls), first_count)

    def test_intraday_derived_bars_do_not_cross_session_close(self):
        api = FakeAPI(rows_for_day(count=76))
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneIndexHistoryClient(api, cache_dir=folder, sleep=lambda _: None)
            frames, _ = client.fetch_timeframes("NIFTY", "NSE", "123",
                session_date=date(2026, 12, 8),
                as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
        # The final 5-minute bar ends at 15:35 and is not a completed exchange bar.
        self.assertNotIn(pd.Timestamp("2026-12-07 15:30", tz=IST), frames["5m"].index)
        self.assertTrue(all(stamp.time().strftime("%H:%M") < "15:30" for stamp in frames["20m"].index))


    def test_twenty_minute_resampling_is_anchored_to_0915_each_session(self):
        stamps = [
            pd.Timestamp(day, tz=IST) + pd.Timedelta(hours=9, minutes=15)
            + pd.Timedelta(minutes=5 * i)
            for day in ("2026-12-04", "2026-12-07")
            for i in range(75)
        ]
        values = list(range(len(stamps)))
        frame = pd.DataFrame({
            "Open": [100 + value for value in values],
            "High": [101 + value for value in values],
            "Low": [99 + value for value in values],
            "Close": [100.5 + value for value in values],
            "Volume": [10] * len(values),
        }, index=pd.DatetimeIndex(stamps))
        result = _resample(frame, "20min")
        expected_one_session = [
            pd.Timestamp("2026-12-04 09:15", tz=IST) + pd.Timedelta(minutes=20 * i)
            for i in range(19)
        ]
        expected = expected_one_session + [
            stamp + pd.Timedelta(days=3) for stamp in expected_one_session
        ]
        self.assertEqual(list(result.index), expected)
        self.assertTrue(all(stamp.minute in (15, 35, 55) for stamp in result.index))
        self.assertNotIn(pd.Timestamp("2026-12-04 00:15", tz=IST), result.index)


if __name__ == "__main__":
    unittest.main()
