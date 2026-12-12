import unittest
from unittest.mock import call, patch

from scanner.live.angelone import (
    build_index_spot_token_map,
    build_symbol_token_map,
    load_universe_token_map,
    validate_core_universe_coverage,
)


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


    def test_maps_only_the_three_supported_index_spots_and_vix_reference(self):
        master = [
            {"exch_seg": "NSE", "instrumenttype": "AMXIDX", "symbol": "NIFTY", "token": "99926000", "name": "NIFTY"},
            {"exch_seg": "NSE", "instrumenttype": "AMXIDX", "symbol": "BANKNIFTY", "token": "99926009", "name": "BANKNIFTY"},
            {"exch_seg": "BSE", "instrumenttype": "AMXIDX", "symbol": "SENSEX", "token": "99919000", "name": "SENSEX"},
            {"exch_seg": "NSE", "instrumenttype": "AMXIDX", "symbol": "INDIA VIX", "token": "99926017", "name": "INDIA VIX"},
            {"exch_seg": "NFO", "instrumenttype": "OPTIDX", "symbol": "INDIAVIX26DEC26CE", "token": "700001", "name": "INDIAVIX"},
        ]
        result = build_index_spot_token_map(master)
        self.assertEqual(result, {
            1: {
                "99926000": "NIFTY",
                "99926009": "BANKNIFTY",
                "99926017": "INDIA VIX",
            },
            3: {"99919000": "SENSEX"},
        })
        self.assertNotIn("700001", {
            token for exchange_tokens in result.values() for token in exchange_tokens
        })

    def test_rejects_ambiguous_spot_tokens_for_same_index(self):
        master = [
            {"exch_seg": "NSE", "instrumenttype": "AMXIDX", "symbol": "NIFTY", "token": "99926000", "name": "NIFTY"},
            {"exch_seg": "NSE", "instrumenttype": "AMXIDX", "symbol": "NIFTY50", "token": "99926001", "name": "NIFTY"},
        ]
        with self.assertRaisesRegex(RuntimeError, "ambiguous NIFTY spot tokens"):
            build_index_spot_token_map(master)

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

    def test_unmapped_constituent_triggers_one_forced_instrument_master_refresh(self):
        initial_master = [self.master[0]]
        refreshed_master = [
            self.master[0],
            {
                "exch_seg": "NSE",
                "instrumenttype": "",
                "symbol": "NEWSTOCK-EQ",
                "token": "98765",
                "name": "NEWSTOCK",
            },
        ]
        with patch(
            "scanner.live.angelone.load_instrument_master",
            side_effect=[initial_master, refreshed_master],
        ) as load_master:
            mapped, missing = load_universe_token_map(
                ["RELIANCE.NS", "NEWSTOCK.NS"],
                minimum_coverage=1.0,
            )

        self.assertEqual(mapped, {"RELIANCE.NS": "2885", "NEWSTOCK.NS": "98765"})
        self.assertEqual(missing, [])
        self.assertEqual(
            load_master.call_args_list,
            [
                call(cache_path=None),
                call(cache_path=None, force_refresh=True),
            ],
        )

    def test_universe_with_complete_mapping_does_not_force_refresh(self):
        with patch(
            "scanner.live.angelone.load_instrument_master",
            return_value=self.master,
        ) as load_master:
            mapped, missing = load_universe_token_map(
                ["RELIANCE.NS", "TCS.NS"],
                minimum_coverage=1.0,
            )

        self.assertEqual(len(mapped), 2)
        self.assertEqual(missing, [])
        load_master.assert_called_once_with(cache_path=None)


if __name__ == "__main__":
    unittest.main()
