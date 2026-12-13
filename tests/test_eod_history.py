import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from scanner.live.eod_history import (
    AngelOneDailyHistoryClient,
    MINIMUM_HISTORY_BARS,
    normalize_candles,
)


def candle_rows(count=225, start="2025-01-01"):
    dates = pd.bdate_range(start=start, periods=count)
    return [
        [stamp.strftime("%Y-%m-%dT00:00:00+05:30"), 100, 105, 98, 102, 10000]
        for stamp in dates
    ]


class FakeClock:
    def __init__(self):
        self.value = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.value

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.value += seconds


class FakeAPI:
    def __init__(self, response=None):
        self.response = response or {"status": True, "data": candle_rows()}
        self.calls = []

    def getCandleData(self, params):
        self.calls.append(dict(params))
        return self.response


class AngelOneDailyHistoryTests(unittest.TestCase):
    def test_normalize_candles_validates_and_normalizes_dates(self):
        rows = [
            ["2026-12-04T09:15:00+05:30", 100, 105, 98, 102, 1000],
            ["2026-12-04T15:30:00+05:30", 101, 106, 99, 104, 1200],
            ["2026-12-05T00:00:00+05:30", 100, 99, 98, 101, 500],
            ["bad-date", 100, 105, 98, 102, 1000],
        ]
        frame = normalize_candles(rows)
        self.assertEqual(len(frame), 1)
        self.assertEqual(frame.index[0], pd.Timestamp("2026-12-04"))
        self.assertEqual(float(frame.iloc[0]["Close"]), 104.0)

    def test_historical_request_uses_nse_daily_interval(self):
        api = FakeAPI()
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneDailyHistoryClient(api, cache_dir=folder, sleep=lambda _: None)
            frame, source = client.fetch_history(
                "ABC.NS",
                "12345",
                target_date=date(2025, 11, 14),
                as_of=datetime(2025, 11, 14, 18, 0, tzinfo=ZoneInfo("Asia/Kolkata")),
            )
        self.assertEqual(source, "ANGELONE_HISTORICAL")
        self.assertFalse(frame.empty)
        self.assertEqual(api.calls[0]["exchange"], "NSE")
        self.assertEqual(api.calls[0]["symboltoken"], "12345")
        self.assertEqual(api.calls[0]["interval"], "ONE_DAY")
        self.assertEqual(api.calls[0]["todate"], "2025-11-14 15:30")

    def test_current_cache_skips_rest_request(self):
        api = FakeAPI()
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneDailyHistoryClient(api, cache_dir=folder, sleep=lambda _: None)
            cached = normalize_candles(candle_rows(MINIMUM_HISTORY_BARS))
            cached.to_csv(client._cache_path("ABC.NS", "12345"), index=True, index_label="Date")
            target = cached.index[-1].date()
            frame, source = client.fetch_history("ABC.NS", "12345", target_date=target)
        self.assertEqual(source, "CACHE_CURRENT")
        self.assertEqual(len(frame), MINIMUM_HISTORY_BARS)
        self.assertEqual(api.calls, [])

    def test_current_short_history_cache_is_reused_without_rest_request(self):
        api = FakeAPI()
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneDailyHistoryClient(api, cache_dir=folder, sleep=lambda _: None)
            cached = normalize_candles(candle_rows(180))
            cached.to_csv(client._cache_path("NEWIPO", "54321"), index=True, index_label="Date")
            target = cached.index[-1].date()
            frame, source = client.fetch_history("NEWIPO", "54321", target_date=target)
        self.assertEqual(source, "CACHE_INSUFFICIENT_CURRENT")
        self.assertEqual(len(frame), 180)
        self.assertEqual(api.calls, [])

    def test_rate_limit_response_uses_long_backoff_then_retries(self):
        class SequenceAPI:
            def __init__(self):
                self.calls = []
                self.responses = [
                    {"status": False, "message": "Too many requests", "errorcode": "AB1021", "data": None},
                    {"status": True, "data": candle_rows()},
                ]

            def getCandleData(self, params):
                self.calls.append(dict(params))
                return self.responses.pop(0)

        api = SequenceAPI()
        clock = FakeClock()
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneDailyHistoryClient(
                api, cache_dir=folder, sleep=clock.sleep, monotonic=clock.monotonic
            )
            frame = client._request_candles("12345", date(2025, 1, 1), date(2025, 11, 1))
        self.assertFalse(frame.empty)
        self.assertEqual(len(api.calls), 2)
        self.assertIn(60.0, clock.sleeps)

    def test_incremental_request_is_rate_limited(self):
        api = FakeAPI()
        clock = FakeClock()
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneDailyHistoryClient(
                api,
                cache_dir=folder,
                sleep=clock.sleep,
                monotonic=clock.monotonic,
            )
            client._request_candles("1", date(2025, 1, 1), date(2025, 2, 1))
            client._request_candles("2", date(2025, 1, 1), date(2025, 2, 1))
        self.assertEqual(len(api.calls), 2)
        self.assertGreaterEqual(clock.sleeps[-1], 1.5)

    def test_rejects_request_pacing_above_published_quota(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                AngelOneDailyHistoryClient(
                    FakeAPI(),
                    cache_dir=folder,
                    min_request_interval_seconds=1.0,
                )

    def test_non_success_response_fails_closed(self):
        api = FakeAPI({"status": False, "message": "invalid token", "errorcode": "AB1004"})
        with tempfile.TemporaryDirectory() as folder:
            client = AngelOneDailyHistoryClient(api, cache_dir=folder, sleep=lambda _: None)
            with self.assertRaisesRegex(RuntimeError, "historical candle request failed"):
                client._request_candles("1", date(2025, 1, 1), date(2025, 2, 1))


if __name__ == "__main__":
    unittest.main()
