import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from market_structure.consumer import read_market_map_status
from market_structure.store import MarketMapStore

IST = ZoneInfo("Asia/Kolkata")
DAY = date(2026, 12, 8)


def valid_map():
    return {
        "underlying": "NIFTY",
        "session_date": DAY.isoformat(),
        "generated_at_ist": datetime(2026, 12, 8, 8, 45, tzinfo=IST).isoformat(),
        "locked_for_session": True,
        "previous_session": {"pdh": 26000, "pdl": 25800, "close": 25900},
        "previous_week": {"pwh": 26100, "pwl": 25500},
        "cpr": {"pivot": 25950, "tc": 26000, "bc": 25900},
        "zones": [{"kind": "SUPPORT", "low": 25800, "high": 25850}],
        "elliott_wave": {
            "enabled": True,
            "timeframes": {
                "1d": {
                    "status": "CANDIDATE",
                    "direction": "BULLISH",
                    "candidates": [{
                        "direction": "BULLISH",
                        "labels": [{"wave_label": "0", "price": 25800}],
                        "confirmed_through": "2026-12-07T15:30:00+05:30",
                    }],
                },
            },
            "disclaimer": "Research context only.",
        },
        "timeframes_used": ["1d", "4h", "1h", "15m", "5m"],
        "warnings": [],
    }


class MarketMapConsumerTests(unittest.TestCase):
    def test_reads_locked_map_without_modifying_it(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketMapStore(folder)
            store.save("NIFTY", valid_map())
            before = store.path_for("NIFTY", DAY).read_bytes()
            result = read_market_map_status(session_date=DAY, root=folder)
            after = store.path_for("NIFTY", DAY).read_bytes()
            self.assertEqual(result["NIFTY"]["status"], "LOCKED")
            self.assertEqual(result["NIFTY"]["cpr"]["pivot"], 25950)
            self.assertEqual(result["NIFTY"]["elliott_wave"]["timeframes"]["1d"]["status"], "CANDIDATE")
            self.assertEqual(before, after)

    def test_reports_missing_indexes_independently(self):
        with tempfile.TemporaryDirectory() as folder:
            result = read_market_map_status(session_date=DAY, root=folder)
            self.assertEqual(set(result), {"NIFTY", "BANKNIFTY", "SENSEX"})
            self.assertTrue(all(item["status"] == "MISSING" for item in result.values()))

    def test_reports_corrupt_snapshot_as_invalid_not_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MarketMapStore(folder)
            path = store.path_for("SENSEX", DAY)
            path.parent.mkdir(parents=True)
            path.write_text("{bad json", encoding="utf-8")
            result = read_market_map_status(session_date=DAY, root=folder)
            self.assertEqual(result["SENSEX"]["status"], "INVALID")
            self.assertEqual(result["NIFTY"]["status"], "MISSING")


if __name__ == "__main__":
    unittest.main()
