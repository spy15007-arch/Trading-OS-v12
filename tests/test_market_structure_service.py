import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from market_structure.service import (
    MarketMapGenerationError,
    generate_preopen_market_map,
    REQUIRED_TIMEFRAMES,
)
from market_structure.store import MarketMapStore

IST = ZoneInfo("Asia/Kolkata")
SESSION = date(2026, 12, 8)
GENERATED = datetime(2026, 12, 8, 8, 30, tzinfo=IST)


def make_frames():
    days = pd.bdate_range(end="2026-12-07", periods=60)
    result = {}
    for timeframe in REQUIRED_TIMEFRAMES:
        idx = days if timeframe == "1d" else pd.DatetimeIndex([
            pd.Timestamp(day.date()).tz_localize(IST) + pd.Timedelta(hours=10)
            for day in days
        ])
        values = [25000 + i * 3 + (i % 7) * 2 for i in range(len(idx))]
        result[timeframe] = pd.DataFrame({
            "Open": values,
            "High": [v + 15 for v in values],
            "Low": [v - 15 for v in values],
            "Close": [v + (2 if i % 2 else -2) for i, v in enumerate(values)],
            "Volume": [1000] * len(values),
        }, index=idx)
    return result


class FakeHistoryClient:
    def __init__(self, frames):
        self.frames = frames
        self.calls = 0

    def fetch_timeframes(self, *args, **kwargs):
        self.calls += 1
        return self.frames, {name: "FIXTURE" for name in self.frames}



def run_preopen(*args, **kwargs):
    kwargs.setdefault("clock", lambda: GENERATED)
    return generate_preopen_market_map(*args, **kwargs)


class PreopenMarketMapServiceTests(unittest.TestCase):
    def test_generates_and_persists_complete_map_for_index(self):
        with tempfile.TemporaryDirectory() as folder:
            client = FakeHistoryClient(make_frames())
            store = MarketMapStore(Path(folder))
            result = run_preopen(
                client, store, symbol="NIFTY", exchange="NSE", token="999",
                session_date=SESSION, generated_at=GENERATED,
            )
            self.assertEqual(result["status"], "LOCKED")
            self.assertTrue(Path(result["path"]).is_file())
            loaded = store.load("NIFTY", SESSION)
            self.assertEqual(loaded["underlying"], "NIFTY")
            self.assertEqual(set(loaded["timeframes_used"]), set(REQUIRED_TIMEFRAMES))
            self.assertEqual(loaded["data_sources"]["1d"], "FIXTURE")
            self.assertEqual(loaded["generated_at_ist"], GENERATED.isoformat())

    def test_existing_map_is_returned_without_refresh_or_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            client = FakeHistoryClient(make_frames())
            store = MarketMapStore(Path(folder))
            first = run_preopen(
                client, store, symbol="BANKNIFTY", exchange="NSE", token="123",
                session_date=SESSION, generated_at=GENERATED,
            )
            second = run_preopen(
                client, store, symbol="BANKNIFTY", exchange="NSE", token="123",
                session_date=SESSION, generated_at=GENERATED,
            )
            self.assertEqual(second["status"], "ALREADY_LOCKED")
            self.assertEqual(client.calls, 1)
            self.assertEqual(first["market_map"], second["market_map"])

    def test_concurrent_worker_winner_is_returned_without_overwrite(self):
        from market_structure.store import MarketMapAlreadyExists

        class WinnerStore(MarketMapStore):
            def save(self, symbol, market_map):
                super().save(symbol, market_map)
                raise MarketMapAlreadyExists("Concurrent worker created the snapshot.")

        with tempfile.TemporaryDirectory() as folder:
            store = WinnerStore(Path(folder))
            result = run_preopen(
                FakeHistoryClient(make_frames()), store,
                symbol="NIFTY", exchange="NSE", token="999",
                session_date=SESSION, generated_at=GENERATED,
            )
            self.assertEqual(result["status"], "ALREADY_LOCKED")
            self.assertEqual(store.load("NIFTY", SESSION), result["market_map"])

    def test_missing_timeframe_fails_closed_without_persisting(self):
        with tempfile.TemporaryDirectory() as folder:
            frames = make_frames()
            del frames["15m"]
            store = MarketMapStore(Path(folder))
            with self.assertRaisesRegex(MarketMapGenerationError, "missing timeframes: 15m"):
                run_preopen(
                    FakeHistoryClient(frames), store, symbol="SENSEX", exchange="BSE", token="456",
                    session_date=SESSION, generated_at=GENERATED,
                )
            self.assertEqual(store.status("SENSEX", SESSION)["status"], "MISSING")

    def test_insufficient_history_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            frames = make_frames()
            frames["5m"] = frames["5m"].iloc[:10]
            store = MarketMapStore(Path(folder))
            with self.assertRaisesRegex(MarketMapGenerationError, "5m=10"):
                run_preopen(
                    FakeHistoryClient(frames), store, symbol="NIFTY", exchange="NSE", token="999",
                    session_date=SESSION, generated_at=GENERATED,
                )
            self.assertEqual(store.status("NIFTY", SESSION)["status"], "MISSING")


    def test_map_is_not_locked_if_history_fetch_finishes_at_cutoff(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketMapStore(Path(folder))
            late = datetime(2026, 12, 8, 9, 15, tzinfo=IST)
            with self.assertRaisesRegex(MarketMapGenerationError, "finished at or after 09:15"):
                run_preopen(
                    FakeHistoryClient(make_frames()), store,
                    symbol="NIFTY", exchange="NSE", token="999",
                    session_date=SESSION, generated_at=GENERATED,
                    clock=lambda: late,
                )
            self.assertEqual(store.status("NIFTY", SESSION)["status"], "MISSING")


    def test_map_is_not_persisted_if_calculation_crosses_cutoff(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketMapStore(Path(folder))
            late = datetime(2026, 12, 8, 9, 15, tzinfo=IST)
            times = [GENERATED, GENERATED, late]
            with self.assertRaisesRegex(MarketMapGenerationError, "finished at or after 09:15"):
                run_preopen(
                    FakeHistoryClient(make_frames()), store,
                    symbol="BANKNIFTY", exchange="NSE", token="123",
                    session_date=SESSION, generated_at=GENERATED,
                    clock=lambda: times.pop(0),
                )
            self.assertEqual(store.status("BANKNIFTY", SESSION)["status"], "MISSING")

    def test_rejects_vix_as_underlying(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "Unsupported index underlying"):
                run_preopen(
                    FakeHistoryClient(make_frames()), MarketMapStore(Path(folder)),
                    symbol="INDIA VIX", exchange="NSE", token="999",
                    session_date=SESSION, generated_at=GENERATED,
                )


if __name__ == "__main__":
    unittest.main()
