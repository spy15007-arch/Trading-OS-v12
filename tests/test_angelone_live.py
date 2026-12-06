import unittest

from scanner.live.angelone import build_symbol_token_map, validate_core_universe_coverage


class AngelOneInstrumentMapTests(unittest.TestCase):
    def setUp(self):
        # Actual Angel One OpenAPIScripMaster raw field names.
        # Cash-equity instrumenttype is commonly blank in this file.
        self.master = [
            {
                "exch_seg": "NSE",
                "instrumenttype": "",
                "symbol": "RELIANCE-EQ",
                "token": "2885",
                "name": "RELIANCE",
            },
            {
                "exch_seg": "NSE",
                "instrumenttype": "",
                "symbol": "TCS-EQ",
                "token": "11536",
                "name": "TCS",
            },
            {
                "exch_seg": "NFO",
                "instrumenttype": "FUTSTK",
                "symbol": "RELIANCE26DEC26FUT",
                "token": "50000",
                "name": "RELIANCE",
            },
            {
                "exch_seg": "BSE",
                "instrumenttype": "",
                "symbol": "INFY-EQ",
                "token": "999",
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

    def test_core_nifty_100_requires_all_symbols_to_be_mapped(self):
        core = [f"CORE{i}.NS" for i in range(100)]
        mapped = {symbol: str(index) for index, symbol in enumerate(core)}
        validate_core_universe_coverage(core, mapped)

    def test_core_nifty_100_blocks_if_any_symbol_is_unmapped(self):
        core = [f"CORE{i}.NS" for i in range(100)]
        mapped = {symbol: str(index) for index, symbol in enumerate(core[:-1])}
        with self.assertRaisesRegex(RuntimeError, "core Nifty 100 coverage is incomplete"):
            validate_core_universe_coverage(core, mapped)

    def test_supports_normalized_smartapi_quote_field_names(self):
        normalized_master = [
            {
                "exchange": "NSE",
                "instrumenttype": "EQ",
                "tradingsymbol": "INFY-EQ",
                "symboltoken": "1594",
                "name": "INFY",
            }
        ]
        mapped, missing = build_symbol_token_map(["INFY.NS"], normalized_master)
        self.assertEqual(mapped, {"INFY.NS": "1594"})
        self.assertEqual(missing, [])

    def test_accepts_nse_cash_segment_alias(self):
        master = [{
            "exch_seg": "nse_cm",
            "instrumenttype": "",
            "symbol": "INFY-EQ",
            "token": "1594",
            "name": "INFY",
        }]
        mapped, missing = build_symbol_token_map(["INFY.NS"], master)
        self.assertEqual(mapped, {"INFY.NS": "1594"})
        self.assertEqual(missing, [])

    def test_reports_unmapped_universe_symbols(self):
        mapped, missing = build_symbol_token_map(
            ["RELIANCE.NS", "UNKNOWN.NS"], self.master
        )
        self.assertIn("RELIANCE.NS", mapped)
        self.assertEqual(missing, ["UNKNOWN.NS"])


if __name__ == "__main__":
    unittest.main()
