from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timezone, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from scanner.live.candles import CandleBuilder, supported_index_spot_tokens
from hub_app import feed_is_active
from scanner.live.angelone import (
    build_index_spot_token_map,
    build_index_futures_token_map,
    build_shared_subscription_map,
)


def index_row(exchange: str, name: str, symbol: str, token: str) -> dict:
    return {
        "exch_seg": exchange,
        "name": name,
        "symbol": symbol,
        "token": token,
        "instrumenttype": "AMXIDX",
    }


class SharedFeedMappingTests(unittest.TestCase):
    def setUp(self):
        self.records = [
            index_row("NSE", "NIFTY 50", "NIFTY", "99926000"),
            index_row("NSE", "NIFTY BANK", "BANKNIFTY", "99926009"),
            index_row("BSE", "SENSEX", "SENSEX", "99919000"),
            index_row("NSE", "INDIA VIX", "INDIA VIX", "99926017"),
        ]


    def test_index_candle_map_includes_only_three_supported_spots_not_vix_or_futures(self):
        exchange_map = {
            1: {"99926000": "NIFTY", "99926009": "BANKNIFTY", "99926017": "INDIA VIX"},
            3: {"99919000": "SENSEX"},
            2: {"8001": "NIFTY FUTURES"},
        }
        self.assertEqual(supported_index_spot_tokens(exchange_map), {
            "99926000": "NIFTY",
            "99926009": "BANKNIFTY",
            "99919000": "SENSEX",
        })

    def test_index_candle_map_rejects_missing_or_duplicate_spot_tokens(self):
        with self.assertRaisesRegex(ValueError, "Missing supported"):
            supported_index_spot_tokens({1: {"99926000": "NIFTY"}})
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            supported_index_spot_tokens({
                1: {"99926000": "NIFTY", "99926001": "NIFTY", "99926009": "BANKNIFTY"},
                3: {"99919000": "SENSEX"},
            })

    def test_index_spot_builder_processes_ticks_and_persists_csv(self):
        ist = ZoneInfo("Asia/Kolkata")
        stamp = datetime(2026, 12, 9, 9, 16, 10, tzinfo=ist)
        builder = CandleBuilder({"99926000": "NIFTY"})
        tick = {
            "token": "99926000",
            "exchange_timestamp": int(stamp.timestamp() * 1000),
            "last_traded_price": 2600010,
            "volume_trade_for_the_day": 100,
            "last_traded_quantity": 10,
        }
        self.assertTrue(builder.process_tick(tick))
        later = dict(tick)
        later["exchange_timestamp"] = int((stamp.replace(second=20)).timestamp() * 1000)
        later["last_traded_price"] = 2600510
        later["volume_trade_for_the_day"] = 125
        self.assertTrue(builder.process_tick(later))
        self.assertFalse(builder.process_tick(tick))
        with tempfile.TemporaryDirectory() as folder:
            path = builder.save_csv(Path(folder) / "index_5m.csv")
            import pandas as pd
            frame = pd.read_csv(path)
        self.assertEqual(len(frame), 1)
        self.assertEqual(frame.iloc[0]["symbol"], "NIFTY")
        self.assertEqual(frame.iloc[0]["open"], 26000.10)
        self.assertEqual(frame.iloc[0]["high"], 26005.10)
        self.assertEqual(frame.iloc[0]["close"], 26005.10)
        self.assertEqual(frame.iloc[0]["volume"], 125)
        self.assertEqual(frame.iloc[0]["tick_count"], 2)

    def test_resolves_all_four_shared_index_spot_tokens_from_master(self):
        result = build_index_spot_token_map(self.records)
        self.assertEqual(
            result,
            {
                1: {
                    "99926000": "NIFTY",
                    "99926009": "BANKNIFTY",
                    "99926017": "INDIA VIX",
                },
                3: {"99919000": "SENSEX"},
            },
        )

    def test_combines_stock_and_index_tokens_into_one_exchange_map(self):
        exchange_map, labels = build_shared_subscription_map(
            {"AAA.NS": "101", "BBB.NS": "102"},
            self.records,
        )
        self.assertEqual(exchange_map[1]["101"], "AAA.NS")
        self.assertEqual(exchange_map[1]["102"], "BBB.NS")
        self.assertEqual(exchange_map[1]["99926000"], "NIFTY")
        self.assertEqual(exchange_map[1]["99926017"], "INDIA VIX")
        self.assertEqual(exchange_map[3]["99919000"], "SENSEX")
        self.assertEqual(labels["101"], "AAA.NS")
        self.assertEqual(labels["99919000"], "SENSEX")
        self.assertEqual(sum(len(items) for items in exchange_map.values()), 6)

    def test_missing_required_index_token_fails_closed(self):
        records = self.records[:-1]
        with self.assertRaisesRegex(RuntimeError, "INDIA VIX"):
            build_index_spot_token_map(records)

    def test_combined_subscription_limit_is_enforced(self):
        stocks = {f"STOCK{i}.NS": str(100000 + i) for i in range(1000)}
        with self.assertRaisesRegex(RuntimeError, "1000-token"):
            build_shared_subscription_map(stocks, self.records)

    def test_front_month_index_futures_are_resolved_from_master(self):
        futures = [
            {"exch_seg": "NFO", "name": "NIFTY", "symbol": "NIFTY26NOVFUT",
             "instrumenttype": "FUTIDX", "expiry": "26NOV2026", "token": "8001"},
            {"exch_seg": "NFO", "name": "NIFTY", "symbol": "NIFTY31DEC26FUT",
             "instrumenttype": "FUTIDX", "expiry": "31DEC2026", "token": "8002"},
            {"exch_seg": "NFO", "name": "BANKNIFTY", "symbol": "BANKNIFTY30DEC26FUT",
             "instrumenttype": "FUTIDX", "expiry": "30DEC2026", "token": "8003"},
            {"exch_seg": "BFO", "name": "SENSEX", "symbol": "SENSEX24DEC26FUT",
             "instrumenttype": "FUTIDX", "expiry": "24DEC2026", "token": "8004"},
            {"exch_seg": "NFO", "name": "INDIA VIX", "symbol": "INDIAVIXFUT",
             "instrumenttype": "FUTIDX", "expiry": "31DEC2026", "token": "8005"},
        ]
        result = build_index_futures_token_map(futures, as_of=date(2026, 12, 7))
        self.assertEqual(result[2]["8002"], "NIFTY FUTURES")
        self.assertEqual(result[2]["8003"], "BANKNIFTY FUTURES")
        self.assertEqual(result[4]["8004"], "SENSEX FUTURES")
        self.assertNotIn("8001", result[2])
        self.assertNotIn("8005", result.get(2, {}))

    def test_futures_resolver_rolls_to_next_contract_after_expiry(self):
        futures = [
            {"exch_seg": "NFO", "name": "NIFTY", "instrumenttype": "FUTIDX",
             "expiry": "31DEC2026", "token": "8101"},
            {"exch_seg": "NFO", "name": "NIFTY", "instrumenttype": "FUTIDX",
             "expiry": "28JAN2027", "token": "8102"},
        ]
        result = build_index_futures_token_map(futures, as_of=date(2027, 1, 1))
        self.assertEqual(result[2], {"8102": "NIFTY FUTURES"})

    def test_shared_subscription_includes_futures_without_a_second_socket(self):
        futures = [
            {"exch_seg": "NFO", "name": "NIFTY", "instrumenttype": "FUTIDX",
             "expiry": "31DEC2026", "token": "8201"},
            {"exch_seg": "NFO", "name": "BANKNIFTY", "instrumenttype": "FUTIDX",
             "expiry": "31DEC2026", "token": "8202"},
            {"exch_seg": "BFO", "name": "SENSEX", "instrumenttype": "FUTIDX",
             "expiry": "31DEC2026", "token": "8203"},
        ]
        exchange_map, labels = build_shared_subscription_map(
            {"AAA.NS": "101"}, self.records + futures
        )
        self.assertEqual(exchange_map[2]["8201"], "NIFTY FUTURES")
        self.assertEqual(exchange_map[2]["8202"], "BANKNIFTY FUTURES")
        self.assertEqual(exchange_map[4]["8203"], "SENSEX FUTURES")
        self.assertEqual(labels["8203"], "SENSEX FUTURES")


if __name__ == "__main__":
    unittest.main()



class ControlCentreFeedHealthTests(unittest.TestCase):
    def test_connected_socket_with_stale_exchange_ticks_is_not_active(self):
        stamp = datetime.now(timezone.utc).isoformat()
        self.assertFalse(feed_is_active({
            "connection": "CONNECTED", "status": "STALE", "updated_at_ist": stamp
        }))

    def test_only_receiving_fresh_feed_is_active(self):
        stamp = datetime.now(timezone.utc).isoformat()
        self.assertTrue(feed_is_active({
            "connection": "CONNECTED", "status": "RECEIVING", "updated_at_ist": stamp
        }))
        self.assertFalse(feed_is_active({
            "connection": "CONNECTED", "status": "WAITING_FOR_TICKS", "updated_at_ist": stamp
        }))
