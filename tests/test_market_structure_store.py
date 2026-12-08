import json
import unittest
from datetime import date, datetime
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from market_structure.store import (
    InvalidMarketMap, MarketMapAlreadyExists, MarketMapStore,
    validate_market_map,
)

IST = ZoneInfo("Asia/Kolkata")


def sample_map(day="2026-12-08", underlying="NIFTY"):
    return {
        "underlying": underlying,
        "schema_version": 1,
        "session_date": day,
        "generated_at_ist": datetime.fromisoformat(day + "T08:55:00+05:30").isoformat(),
        "locked_for_session": True,
        "previous_session": {"high": 101, "low": 99, "close": 100, "pdh": 101, "pdl": 99},
        "cpr": {"pivot": 100, "tc": 100.5, "bc": 99.5},
        "timeframes_used": ["1d", "4h"],
        "warnings": ["Lower timeframes unavailable"],
    }


class MarketMapStoreTests(unittest.TestCase):
    def test_save_and_load_isolated_by_underlying_and_date(self):
        with TemporaryDirectory() as root:
            store = MarketMapStore(root)
            path = store.save("NIFTY", sample_map())
            self.assertTrue(path.is_file())
            self.assertEqual(store.load("NIFTY", date(2026, 12, 8)), sample_map())
            self.assertIsNone(store.load("BANKNIFTY", date(2026, 12, 8)))
            self.assertIsNone(store.load("NIFTY", date(2026, 12, 9)))

    def test_same_underlying_session_is_immutable(self):
        with TemporaryDirectory() as root:
            store = MarketMapStore(root)
            store.save("NIFTY", sample_map())
            changed = sample_map()
            changed["cpr"]["pivot"] = 999
            with self.assertRaises(MarketMapAlreadyExists):
                store.save("NIFTY", changed)
            self.assertEqual(store.load("NIFTY", "2026-12-08")["cpr"]["pivot"], 100)

    def test_each_supported_index_has_its_own_snapshot(self):
        with TemporaryDirectory() as root:
            store = MarketMapStore(root)
            for symbol in ("NIFTY", "BANKNIFTY", "SENSEX"):
                store.save(symbol, sample_map(underlying=symbol))
                self.assertEqual(store.load(symbol, "2026-12-08")["session_date"], "2026-12-08")

    def test_rejects_vix_and_unknown_underlyings(self):
        with TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                MarketMapStore(root).save("INDIA VIX", sample_map())

    def test_rejects_after_open_or_wrong_day_map(self):
        bad = sample_map()
        bad["generated_at_ist"] = "2026-12-08T09:15:00+05:30"
        with self.assertRaises(InvalidMarketMap):
            validate_market_map(bad)
        with self.assertRaises(InvalidMarketMap):
            validate_market_map(sample_map(), "2026-12-09")

    def test_rejects_map_saved_under_another_index_path(self):
        with TemporaryDirectory() as root:
            with self.assertRaisesRegex(InvalidMarketMap, "underlying"):
                MarketMapStore(root).save("BANKNIFTY", sample_map())

    def test_rejects_unlocked_or_missing_required_fields(self):
        bad = sample_map()
        bad["locked_for_session"] = False
        with self.assertRaises(InvalidMarketMap):
            validate_market_map(bad)
        bad = sample_map()
        bad.pop("cpr")
        with self.assertRaises(InvalidMarketMap):
            validate_market_map(bad)

    def test_status_distinguishes_missing_from_locked(self):
        with TemporaryDirectory() as root:
            store = MarketMapStore(root)
            self.assertEqual(store.status("NIFTY", "2026-12-08")["status"], "MISSING")
            store.save("NIFTY", sample_map())
            self.assertEqual(store.status("NIFTY", "2026-12-08")["status"], "LOCKED")

    def test_corrupt_snapshot_is_not_reported_as_valid(self):
        with TemporaryDirectory() as root:
            store = MarketMapStore(root)
            path = store.path_for("NIFTY", "2026-12-08")
            path.parent.mkdir(parents=True)
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(InvalidMarketMap):
                store.load("NIFTY", "2026-12-08")


if __name__ == "__main__":
    unittest.main()
