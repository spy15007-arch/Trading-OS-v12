import tempfile
import unittest
from datetime import date, datetime, timedelta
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
        rows = self.rows.get(params["interval"], []) if isinstance(self.rows, dict) else self.rows
        return {"status": True, "data": rows}


def history_client(api, *, symbol="NIFTY", token="123", **kwargs):
    kwargs.setdefault(
        "previous_session_resolver",
        lambda exchange, session_date: session_date - timedelta(days=1),
    )
    return AngelOneIndexHistoryClient(
        api, token_symbols={str(token): symbol}, **kwargs
    )


def rows_for_day(day="2026-12-07", count=76, minutes=5):
    start = pd.Timestamp(f"{day} 09:15", tz=IST)
    rows = []
    for i in range(count):
        stamp = start + pd.Timedelta(minutes=i * minutes)
        price = 25000 + i
        rows.append([stamp.isoformat(), price, price + 2, price - 2, price + 1, 100])
    return rows


def full_regular_session_rows(day="2026-12-07"):
    sessions = pd.bdate_range(end=pd.Timestamp(day), periods=20)
    output = {"ONE_DAY": [], "ONE_HOUR": [], "FIFTEEN_MINUTE": [], "FIVE_MINUTE": []}
    for day_index, session in enumerate(sessions):
        session_day = session.date().isoformat()
        base = 25000 + day_index
        output["ONE_DAY"].append([
            f"{session_day}T00:00:00+05:30", base, base + 10, base - 10, base + 5, 1000
        ])
        for key, start, periods, frequency in (
            ("ONE_HOUR", "09:15", 6, "1h"),
            ("FIFTEEN_MINUTE", "09:15", 25, "15min"),
            ("FIVE_MINUTE", "09:15", 75, "5min"),
        ):
            stamps = pd.date_range(
                f"{session_day} {start}", periods=periods, freq=frequency, tz=IST
            )
            output[key].extend([
                [stamp.isoformat(), base + i, base + i + 2, base + i - 2, base + i + 1, 100]
                for i, stamp in enumerate(stamps)
            ])
    return output


class IndexHistoryTests(unittest.TestCase):
    def test_normalize_preserves_ist_intraday_timestamps(self):
        frame = normalize_index_candles(rows_for_day(count=2))
        self.assertEqual(len(frame), 2)
        self.assertEqual(str(frame.index.tz), "Asia/Kolkata")
        self.assertEqual(frame.index[0], pd.Timestamp("2026-12-07 09:15", tz=IST))

    def test_normalize_rejects_duplicate_historical_timestamps(self):
        rows = rows_for_day(count=2)
        rows.append(list(rows[0]))
        with self.assertRaisesRegex(ValueError, "Duplicate historical candle timestamps"):
            normalize_index_candles(rows)



    def test_normalize_rejects_duplicate_timestamp_when_one_ohlc_row_is_invalid(self):
        rows = rows_for_day(count=1)
        invalid_duplicate = list(rows[0])
        invalid_duplicate[2] = invalid_duplicate[1] - 1
        rows.append(invalid_duplicate)
        with self.assertRaisesRegex(ValueError, "Duplicate historical candle timestamps"):
            normalize_index_candles(rows)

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
            client = history_client(api, symbol="SENSEX", token="999", cache_dir=folder)
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                client.fetch_timeframes("INDIA VIX", "NSE", "999", session_date=date(2026, 12, 8),
                    as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
            with self.assertRaisesRegex(ValueError, "exchange/token"):
                client.fetch_timeframes("SENSEX", "NSE", "999", session_date=date(2026, 12, 8),
                    as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
            wrong_identity = history_client(api, symbol="BANKNIFTY", token="777", cache_dir=folder)
            with self.assertRaisesRegex(ValueError, "does not resolve"):
                wrong_identity.fetch_timeframes("NIFTY", "NSE", "777",
                    session_date=date(2026, 12, 8),
                    as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
        self.assertEqual(api.calls, [])

    def test_requires_preopen_same_session_asof(self):
        with tempfile.TemporaryDirectory() as folder:
            client = history_client(FakeAPI(), token="999", cache_dir=folder)
            with self.assertRaisesRegex(ValueError, "before 09:15"):
                client.fetch_timeframes("NIFTY", "NSE", "999", session_date=date(2026, 12, 8),
                    as_of=datetime(2026, 12, 8, 9, 15, tzinfo=IST))

    def test_requests_native_intervals_with_correct_exchange_and_token(self):
        api = FakeAPI(full_regular_session_rows())
        with tempfile.TemporaryDirectory() as folder:
            client = history_client(api, symbol="SENSEX", token="12345", cache_dir=folder, sleep=lambda _: None)
            frames, sources = client.fetch_timeframes("SENSEX", "BSE", "12345",
                session_date=date(2026, 12, 8),
                as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
        self.assertEqual([call["interval"] for call in api.calls],
            ["ONE_DAY", "ONE_HOUR", "FIFTEEN_MINUTE", "FIVE_MINUTE"])
        self.assertTrue(all(call["exchange"] == "BSE" and call["symboltoken"] == "12345" for call in api.calls))
        self.assertEqual(sources["4h"], "DERIVED_FROM_1H")
        self.assertEqual(set(frames), {"1d", "4h", "1h", "15m", "5m"})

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

    def test_four_hour_resampling_rejects_a_bucket_with_a_missing_hour(self):
        stamps = pd.date_range(
            "2026-12-07 09:15", periods=4, freq="1h", tz=IST
        ).delete(2)
        frame = pd.DataFrame({
            "Open": [100, 101, 103],
            "High": [101, 102, 104],
            "Low": [99, 100, 102],
            "Close": [100.5, 101.5, 103.5],
            "Volume": [10, 10, 10],
        }, index=stamps)
        result = _resample(frame, "4h")
        self.assertTrue(result.empty)

    def test_rate_pacing_is_at_least_one_point_five_seconds(self):
        now = [0.0]
        sleeps = []
        def monotonic():
            return now[0]
        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds
        api = FakeAPI(full_regular_session_rows())
        with tempfile.TemporaryDirectory() as folder:
            client = history_client(api, token="123", cache_dir=folder, sleep=sleep, monotonic=monotonic)
            client.fetch_timeframes("NIFTY", "NSE", "123", session_date=date(2026, 12, 8),
                as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
        self.assertEqual(len(api.calls), 4)
        self.assertTrue(all(value >= 1.5 for value in sleeps))


    def test_incomplete_previous_session_intraday_history_fails_closed(self):
        rows = full_regular_session_rows()
        rows["FIVE_MINUTE"] = rows["FIVE_MINUTE"][:-1]
        api = FakeAPI(rows)
        with tempfile.TemporaryDirectory() as folder:
            client = history_client(api, token="123", cache_dir=folder, sleep=lambda _: None)
            with self.assertRaisesRegex(RuntimeError, "Incomplete 5m history"):
                client.fetch_timeframes(
                    "NIFTY", "NSE", "123",
                    session_date=date(2026, 12, 8),
                    as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST),
                )


    def test_missing_middle_intraday_candles_fail_even_when_final_bar_exists(self):
        for timeframe in ("ONE_HOUR", "FIFTEEN_MINUTE", "FIVE_MINUTE"):
            with self.subTest(timeframe=timeframe):
                rows = full_regular_session_rows()
                periods = {"ONE_HOUR": 6, "FIFTEEN_MINUTE": 25, "FIVE_MINUTE": 75}[timeframe]
                missing_position = len(rows[timeframe]) - periods + 2
                rows[timeframe].pop(missing_position)
                api = FakeAPI(rows)
                with tempfile.TemporaryDirectory() as folder:
                    client = history_client(api, token="123", cache_dir=folder, sleep=lambda _: None)
                    label = {"ONE_HOUR": "1h", "FIFTEEN_MINUTE": "15m", "FIVE_MINUTE": "5m"}[timeframe]
                    with self.assertRaisesRegex(RuntimeError, f"Incomplete {label} session history"):
                        client.fetch_timeframes(
                            "NIFTY", "NSE", "123",
                            session_date=date(2026, 12, 8),
                            as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST),
                        )

    def test_incomplete_fetched_session_is_not_cached_and_can_be_retried(self):
        incomplete = full_regular_session_rows()
        incomplete["FIVE_MINUTE"].pop(len(incomplete["FIVE_MINUTE"]) - 75 + 2)
        api = FakeAPI(incomplete)
        with tempfile.TemporaryDirectory() as folder:
            client = history_client(api, token="123", cache_dir=folder, sleep=lambda _: None)
            kwargs = dict(
                session_date=date(2026, 12, 8),
                as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST),
            )
            with self.assertRaisesRegex(RuntimeError, "Incomplete 5m session history"):
                client.fetch_timeframes("NIFTY", "NSE", "123", **kwargs)
            self.assertFalse(any(Path(folder).glob("*.csv")))

            api.rows = full_regular_session_rows()
            frames, _ = client.fetch_timeframes("NIFTY", "NSE", "123", **kwargs)
            self.assertEqual(len(frames["5m"]), 20 * 75)
            self.assertEqual(len(api.calls), 8)

    def test_stale_history_without_previous_session_candle_fails_closed(self):
        api = FakeAPI(rows_for_day(day="2026-12-04", count=2))
        with tempfile.TemporaryDirectory() as folder:
            client = history_client(api, token="123", cache_dir=folder)
            with self.assertRaisesRegex(RuntimeError, "Stale 1d history"):
                client.fetch_timeframes(
                    "NIFTY", "NSE", "123",
                    session_date=date(2026, 12, 8),
                    as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST),
                )

    def test_cached_history_avoids_repeat_requests(self):
        api = FakeAPI(full_regular_session_rows())
        with tempfile.TemporaryDirectory() as folder:
            client = history_client(api, token="123", cache_dir=folder, sleep=lambda _: None)
            kwargs = dict(session_date=date(2026, 12, 8), as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
            client.fetch_timeframes("NIFTY", "NSE", "123", **kwargs)
            first_count = len(api.calls)
            # Cached bars are through the prior calendar date.
            client.fetch_timeframes("NIFTY", "NSE", "123", **kwargs)
        self.assertEqual(first_count, 4)
        self.assertEqual(len(api.calls), first_count)

    def test_intraday_derived_bars_do_not_cross_session_close(self):
        rows = full_regular_session_rows()
        rows["FIVE_MINUTE"].append([
            "2026-12-07T15:30:00+05:30", 25100, 25102, 25098, 25101, 100
        ])
        api = FakeAPI(rows)
        with tempfile.TemporaryDirectory() as folder:
            client = history_client(api, token="123", cache_dir=folder, sleep=lambda _: None)
            frames, _ = client.fetch_timeframes("NIFTY", "NSE", "123",
                session_date=date(2026, 12, 8),
                as_of=datetime(2026, 12, 8, 8, 30, tzinfo=IST))
        # The final 5-minute bar ends at 15:35 and is not a completed exchange bar.
        self.assertNotIn(pd.Timestamp("2026-12-07 15:30", tz=IST), frames["5m"].index)


if __name__ == "__main__":
    unittest.main()
