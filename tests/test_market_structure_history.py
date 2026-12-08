import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from market_structure.history import (
    AngelOneIndexHistoryClient,
    normalize_index_candles,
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


if __name__ == "__main__":
    unittest.main()
