import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

import run_after_hours_radar as radar
import run_scan


class PartialCoverageReportingTests(unittest.TestCase):
    def test_partial_coverage_is_a_publishable_state(self):
        self.assertEqual(
            radar.determine_scan_status(729, 751, ["CORESTOCK.NS"]),
            "PARTIAL",
        )

    def test_full_coverage_keeps_complete_state(self):
        self.assertEqual(radar.determine_scan_status(751, 751, []), "COMPLETE")

    def test_zero_valid_histories_remains_incomplete(self):
        self.assertEqual(radar.determine_scan_status(0, 751, []), "INCOMPLETE")

    def test_partial_scan_scores_every_symbol_with_valid_history(self):
        valid = pd.DataFrame({"Close": [100.0] * radar.MIN_HISTORY_BARS})
        candidate = {"symbol": "AAA", "score": 82, "setup": "FRESH BREAKOUT"}
        with (
            patch.object(radar, "score_stock", return_value=candidate) as score,
            patch.object(radar, "clean_result", side_effect=lambda item, symbol: {**item, "symbol": symbol}),
            patch.object(radar, "remove_duplicates", side_effect=lambda items: items),
            patch.object(radar, "final_quality_filter", side_effect=lambda items: items),
        ):
            results, raw_count = radar.score_available_stocks(
                ["AAA.NS", "BBB.NS"],
                {"AAA.NS": valid},
                pd.DataFrame(),
            )
        self.assertEqual(score.call_count, 1)
        self.assertEqual(raw_count, 1)
        self.assertEqual([item["symbol"] for item in results], ["AAA.NS"])
        self.assertEqual(results[0]["rank"], 1)

    def test_partial_markdown_contains_candidates_and_coverage_warning(self):
        result = {
            "rank": 1, "symbol": "ABC", "setup": "FRESH BREAKOUT", "score": 86,
            "price": 100, "breakout_pct": 1.2, "rsi": 62, "rvol": 1.8,
            "entry": 100, "stop_loss": 95, "risk": 5,
            "target_1": 105, "target_2": 110, "target_3": 115, "target_4": 120,
        }
        markdown = run_scan.build_markdown(
            [result], "BULLISH", "PARTIAL", "729/751 (97.1%)",
            {"stocks_in_universe": 751, "valid_data_count": 729, "raw_setup_count": 1},
        )
        self.assertIn("Important: partial coverage", markdown)
        self.assertIn("Candidates below were scored only from stocks with valid daily history", markdown)
        self.assertIn("| 1 | ABC | FRESH BREAKOUT |", markdown)

    def test_partial_console_report_prints_available_candidates(self):
        result = {"symbol": "ABC", "setup": "FRESH BREAKOUT", "score": 86, "price": 100, "rsi": 62, "rvol": 1.8}
        output = io.StringIO()
        with redirect_stdout(output):
            run_scan.print_results([result], "BULLISH", "PARTIAL", "729/751 (97.1%)")
        rendered = output.getvalue()
        self.assertIn("PARTIAL COVERAGE", rendered)
        self.assertIn("ABC", rendered)

    def test_save_reports_publishes_partial_csv_markdown_and_summary(self):
        result = {
            "rank": 1, "symbol": "ABC", "setup": "FRESH BREAKOUT", "score": 86,
            "price": 100, "breakout_pct": 1.2, "rsi": 62, "rvol": 1.8,
            "entry": 100, "stop_loss": 95, "risk": 5,
            "target_1": 105, "target_2": 110, "target_3": 115, "target_4": 120,
        }
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch.object(run_scan, "REPORT_DIR", root),
                patch.object(run_scan, "CSV_FILE", root / "swing_scan.csv"),
                patch.object(run_scan, "MARKDOWN_FILE", root / "swing_scan.md"),
                patch.object(run_scan, "SUMMARY_FILE", root / "scan_summary.json"),
            ):
                run_scan.save_reports(
                    [result], "BULLISH", "PARTIAL", "729/751 (97.1%)",
                    {
                        "stocks_in_universe": 751, "valid_data_count": 729,
                        "raw_setup_count": 1, "missing_data_count": 22,
                        "missing_data_symbols": ["XYZ"],
                    },
                )
            self.assertIn("ABC", (root / "swing_scan.csv").read_text(encoding="utf-8"))
            self.assertIn("ABC", (root / "swing_scan.md").read_text(encoding="utf-8"))
            summary = pd.read_json(root / "scan_summary.json", typ="series")
            self.assertEqual(summary["status"], "PARTIAL")
            self.assertEqual(int(summary["qualified_count"]), 1)


if __name__ == "__main__":
    unittest.main()
