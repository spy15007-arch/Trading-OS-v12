import unittest
from unittest.mock import patch

from scanner.core import downloader


class NiftyTotalMarketUniverseTests(unittest.TestCase):
    def test_loads_official_750_stock_constituent_list(self):
        symbols = [f"STOCK{i}.NS" for i in range(750)]
        with patch.object(downloader, "_read_constituents", return_value=symbols) as read:
            result = downloader.get_nifty_total_market_symbols()

        read.assert_called_once_with(downloader.NIFTY_TOTAL_MARKET_URL)
        self.assertEqual(result, symbols)
        self.assertEqual(len(result), 750)

    def test_accepts_official_list_with_751_constituents(self):
        symbols = [f"STOCK{i}.NS" for i in range(751)]
        with patch.object(downloader, "_read_constituents", return_value=symbols):
            result = downloader.get_nifty_total_market_symbols()

        self.assertEqual(result, symbols)
        self.assertEqual(len(result), 751)

    def test_warns_but_keeps_official_list_outside_review_band(self):
        symbols = [f"STOCK{i}.NS" for i in range(790)]
        with (
            patch.object(downloader, "_read_constituents", return_value=symbols),
            patch("builtins.print") as printed,
        ):
            result = downloader.get_nifty_total_market_symbols()

        self.assertEqual(result, symbols)
        self.assertTrue(
            any("WARNING" in str(call) for call in printed.call_args_list)
        )

    def test_rejects_implausible_official_response(self):
        symbols = [f"STOCK{i}.NS" for i in range(400)]
        with patch.object(downloader, "_read_constituents", return_value=symbols):
            with self.assertRaisesRegex(RuntimeError, "Implausible"):
                downloader.get_nifty_total_market_symbols()

    def test_falls_back_to_nifty500_plus_microcap250(self):
        nifty500 = [f"BASE{i}.NS" for i in range(500)]
        microcap = [f"MICRO{i}.NS" for i in range(250)]

        def read_side_effect(url):
            if url == downloader.NIFTY_TOTAL_MARKET_URL:
                raise RuntimeError("temporary archive outage")
            if url == downloader.NIFTY_MICROCAP250_URLS[0]:
                return microcap
            raise AssertionError(f"Unexpected URL: {url}")

        with (
            patch.object(downloader, "_read_constituents", side_effect=read_side_effect),
            patch.object(downloader, "get_nifty500_symbols", return_value=nifty500),
        ):
            result = downloader.get_nifty_total_market_symbols()

        self.assertEqual(len(result), 750)
        self.assertEqual(result[:500], nifty500)
        self.assertEqual(result[500:], microcap)
        self.assertEqual(len(set(result)), 750)


if __name__ == "__main__":
    unittest.main()
