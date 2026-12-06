import unittest

from scanner.live.angelone import build_symbol_token_map


class AngelOneInstrumentMapTests(unittest.TestCase):
    def setUp(self):
        self.master = [
            {
                "exchange": "NSE",
                "instrumenttype": "EQ",
                "tradingsymbol": "RELIANCE-EQ",
                "symboltoken": "2885",
                "name": "RELIANCE",
            },
            {
                "exchange": "NSE",
                "instrumenttype": "EQ",
                "tradingsymbol": "TCS-EQ",
                "symboltoken": "11536",
                "name": "TCS",
            },
            {
                "exchange": "NFO",
                "instrumenttype": "FUTSTK",
                "tradingsymbol": "RELIANCE-FUT",
                "symboltoken": "50000",
                "name": "RELIANCE",
            },
            {
                "exchange": "BSE",
                "instrumenttype": "EQ",
                "tradingsymbol": "INFY-EQ",
                "symboltoken": "999",
                "name": "INFY",
            },
        ]

    def test_maps_only_nse_cash_equity_tokens(self):
        mapped, missing = build_symbol_token_map(
            ["RELIANCE.NS", "TCS.NS"], self.master
        )
        self.assertEqual(mapped, {"RELIANCE.NS": "2885", "TCS.NS": "11536"})
        self.assertEqual(missing, [])

    def test_does_not_map_futures_or_other_exchanges(self):
        mapped, missing = build_symbol_token_map(
            ["RELIANCE.NS", "INFY.NS"], self.master
        )
        self.assertEqual(mapped, {"RELIANCE.NS": "2885"})
        self.assertEqual(missing, ["INFY.NS"])

    def test_reports_unmapped_universe_symbols(self):
        mapped, missing = build_symbol_token_map(
            ["RELIANCE.NS", "UNKNOWN.NS"], self.master
        )
        self.assertIn("RELIANCE.NS", mapped)
        self.assertEqual(missing, ["UNKNOWN.NS"])


if __name__ == "__main__":
    unittest.main()
