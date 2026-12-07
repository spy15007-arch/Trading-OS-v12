import unittest

from scanner.market_positioning import (
    build_market_confluence,
    calculate_option_oi_metrics,
    classify_futures_build_up,
    classify_vix_regime,
)


class FuturesBuildUpTests(unittest.TestCase):
    def classify(self, old_price, new_price, old_oi, new_oi):
        return classify_futures_build_up(
            {"ltp": old_price, "open_interest": old_oi},
            {"ltp": new_price, "open_interest": new_oi},
        )

    def test_long_build_up(self):
        self.assertEqual(self.classify(100, 101, 1000, 1100)["label"], "LONG BUILD-UP")

    def test_short_build_up(self):
        self.assertEqual(self.classify(100, 99, 1000, 1100)["label"], "SHORT BUILD-UP")

    def test_short_covering(self):
        self.assertEqual(self.classify(100, 101, 1000, 900)["label"], "SHORT COVERING")

    def test_long_unwinding(self):
        self.assertEqual(self.classify(100, 99, 1000, 900)["label"], "LONG UNWINDING")

    def test_no_change_is_not_forced_into_direction(self):
        self.assertEqual(self.classify(100, 100, 1000, 1000)["label"], "NO CLEAR BUILD-UP")

    def test_missing_baseline_fails_closed(self):
        self.assertEqual(
            classify_futures_build_up(None, {"ltp": 100, "open_interest": 1000})["label"],
            "INSUFFICIENT DATA",
        )


class OptionOIMetricsTests(unittest.TestCase):
    def test_pcr_oi_change_and_possible_writing_pattern(self):
        previous = [
            {"token": "c1", "option_type": "CE", "strike": 22000, "ltp": 100, "open_interest": 1000},
            {"token": "p1", "option_type": "PE", "strike": 22000, "ltp": 100, "open_interest": 1000},
        ]
        current = [
            {"token": "c1", "option_type": "CE", "strike": 22000, "ltp": 110, "open_interest": 1100, "quote_age_seconds": 5},
            {"token": "p1", "option_type": "PE", "strike": 22000, "ltp": 90, "open_interest": 1300, "quote_age_seconds": 5},
        ]
        result = calculate_option_oi_metrics(current, previous)
        self.assertAlmostEqual(result["pcr"], 1300 / 1100, places=3)
        self.assertEqual(result["call_oi_change"], 100)
        self.assertEqual(result["put_oi_change"], 300)
        self.assertEqual(result["oi_bias"], "POSSIBLE PUT-WRITING PRESSURE")

    def test_stale_quotes_are_excluded(self):
        contracts = [
            {"token": "c1", "option_type": "CE", "strike": 22000,
             "ltp": 100, "open_interest": 1000, "quote_age_seconds": 90},
            {"token": "p1", "option_type": "PE", "strike": 22000,
             "ltp": 100, "open_interest": 1200, "quote_age_seconds": 5},
        ]
        result = calculate_option_oi_metrics(contracts)
        self.assertEqual(result["call_oi"], 0)
        self.assertEqual(result["put_oi"], 1200)
        self.assertIsNone(result["pcr"])

    def test_first_snapshot_does_not_fabricate_oi_change(self):
        current = [
            {"token": "c1", "option_type": "CE", "strike": 22000, "ltp": 100, "open_interest": 1000},
            {"token": "p1", "option_type": "PE", "strike": 22000, "ltp": 100, "open_interest": 1200},
        ]
        result = calculate_option_oi_metrics(current)
        self.assertIsNone(result["call_oi_change"])
        self.assertIsNone(result["put_oi_change"])
        self.assertEqual(result["oi_bias"], "INSUFFICIENT BASELINE")


class MarketConfluenceTests(unittest.TestCase):
    def test_vix_is_risk_regime_not_directional_signal(self):
        self.assertEqual(classify_vix_regime(13), "LOW VOLATILITY")
        self.assertEqual(classify_vix_regime(18), "NORMAL VOLATILITY")
        self.assertEqual(classify_vix_regime(22), "ELEVATED VOLATILITY")
        self.assertEqual(classify_vix_regime(27), "HIGH VOLATILITY")

    def test_missing_group_returns_insufficient_data(self):
        result = build_market_confluence(
            price_trend="BULLISH",
            vix_regime="LOW VOLATILITY",
            futures_label="LONG BUILD-UP",
            option_oi_bias="POSSIBLE PUT-WRITING PRESSURE",
            institutional_bias=None,
        )
        self.assertEqual(result["status"], "INSUFFICIENT DATA")
        self.assertEqual(result["missing"], ["institutional"])

    def test_directional_confluence_requires_three_votes_without_opposition(self):
        bullish = build_market_confluence(
            price_trend="BULLISH",
            vix_regime="NORMAL VOLATILITY",
            futures_label="LONG BUILD-UP",
            option_oi_bias="POSSIBLE PUT-WRITING PRESSURE",
            institutional_bias="BULLISH",
        )
        self.assertEqual(bullish["status"], "BULLISH CONFIRMATION")
        bearish = build_market_confluence(
            price_trend="BEARISH",
            vix_regime="HIGH VOLATILITY",
            futures_label="SHORT BUILD-UP",
            option_oi_bias="POSSIBLE CALL-WRITING PRESSURE",
            institutional_bias="BEARISH",
        )
        self.assertEqual(bearish["status"], "BEARISH CONFIRMATION")

    def test_conflicting_evidence_returns_mixed(self):
        result = build_market_confluence(
            price_trend="BULLISH",
            vix_regime="NORMAL VOLATILITY",
            futures_label="SHORT BUILD-UP",
            option_oi_bias="POSSIBLE PUT-WRITING PRESSURE",
            institutional_bias="BEARISH",
        )
        self.assertEqual(result["status"], "MIXED EVIDENCE")


if __name__ == "__main__":
    unittest.main()
