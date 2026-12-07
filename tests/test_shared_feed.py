from __future__ import annotations

import unittest

from scanner.live.angelone import (
    build_index_spot_token_map,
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


if __name__ == "__main__":
    unittest.main()
