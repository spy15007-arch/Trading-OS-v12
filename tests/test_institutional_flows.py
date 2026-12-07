import unittest
from datetime import date

from scanner.live.institutional_flows import (
    institutional_direction,
    parse_fii_dii_cash,
    parse_participant_oi_csv,
)


class InstitutionalFlowsTests(unittest.TestCase):
    def test_parses_dated_provisional_fii_and_dii_cash_rows(self):
        payload = [
            {"category": "FII/FPI", "date": "07-Dec-2026",
             "buyValue": "15000.50", "sellValue": "13000.25", "netValue": "2000.25"},
            {"category": "DII", "date": "07-Dec-2026",
             "buyValue": "11000", "sellValue": "9000", "netValue": "2000"},
        ]
        result = parse_fii_dii_cash(payload)
        self.assertEqual(result["date"], "2026-12-07")
        self.assertEqual(result["cash"]["FII/FPI"]["net_value_cr"], 2000.25)
        self.assertTrue(result["cash"]["FII/FPI"]["provisional"])
        self.assertEqual(result["cash"]["DII"]["net_value_cr"], 2000)

    def test_rejects_missing_institutional_category(self):
        with self.assertRaisesRegex(ValueError, "FII/FPI and DII"):
            parse_fii_dii_cash([
                {"category": "FII", "date": "07-Dec-2026", "netValue": "100"}
            ])

    def test_parses_participant_index_futures_long_short(self):
        csv_text = (
            "Client Type,Future Index Long,Future Index Short,Future Stock Long,Future Stock Short,"
            "Option Index Call Long,Option Index Call Short,Option Index Put Long,Option Index Put Short\n"
            "FII,120000,90000,100,200,50000,30000,45000,35000\n"
            "DII,30000,20000,50,50,10000,8000,9000,7000\n"
            "PRO,80000,85000,10,10,30000,35000,25000,40000\n"
            "CLIENT,60000,95000,20,30,40000,60000,50000,65000\n"
        )
        result = parse_participant_oi_csv(
            csv_text, report_date=date(2026, 12, 4)
        )
        self.assertEqual(result["participants"]["FII"]["index_futures_net"], 30000)
        self.assertEqual(result["participants"]["DII"]["index_futures_net"], 10000)
        self.assertEqual(result["participants"]["FII"]["index_call_long"], 50000)
        self.assertEqual(result["participants"]["FII"]["index_put_short"], 35000)
        self.assertEqual(result["participants"]["FII"]["index_options_net_total"], 30000)

    def test_direction_uses_fii_futures_and_flags_cash_conflict(self):
        data = {
            "cash": {
                "FII/FPI": {"net_value_cr": 100},
                "DII": {"net_value_cr": 50},
            },
            "participant_oi": {
                "participants": {"FII": {"index_futures_net": 1000}}
            },
        }
        self.assertEqual(institutional_direction(data), "BULLISH")
        data["cash"]["FII/FPI"]["net_value_cr"] = -100
        data["cash"]["DII"]["net_value_cr"] = -50
        self.assertEqual(institutional_direction(data), "MIXED")


if __name__ == "__main__":
    unittest.main()
