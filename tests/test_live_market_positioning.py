import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scanner.market_positioning import build_live_market_positioning


class LiveMarketPositioningTests(unittest.TestCase):
    def test_complete_five_factor_data_produces_bullish_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            options_dir = root / "options_oi"
            options_dir.mkdir()
            now = datetime(2026, 12, 7, 10, 30, tzinfo=timezone.utc)
            stamp_ms = int(now.timestamp() * 1000)

            ticks = []
            for symbol, price, close, oi in (
                ("NIFTY", 10100, 10000, 0),
                ("INDIA VIX", 1800, 1750, 0),
                ("NIFTY FUTURES", 10100, 10000, 1100),
            ):
                ticks.append({
                    "symbol": symbol,
                    "exchange_timestamp": stamp_ms,
                    "last_traded_price": price,
                    "closed_price": close,
                    "volume_trade_for_the_day": 100000,
                    "open_interest": oi,
                })
            (root / "latest_ticks.json").write_text(
                json.dumps({"ticks": ticks}), encoding="utf-8"
            )
            history = {
                "contracts": {
                    "NIFTY FUTURES": [
                        {"token": "9001", "bucket_id": 1, "ltp": 100.0, "open_interest": 1000},
                        {"token": "9001", "bucket_id": 2, "ltp": 100.5, "open_interest": 1050},
                    ]
                }
            }
            (root / "futures_history.json").write_text(
                json.dumps(history), encoding="utf-8"
            )

            previous = [
                {"token": "CE1", "option_type": "CE", "strike": 22000,
                 "ltp": 100, "open_interest": 1000, "quote_age_seconds": 5},
                {"token": "PE1", "option_type": "PE", "strike": 22000,
                 "ltp": 100, "open_interest": 1000, "quote_age_seconds": 5},
            ]
            current = [
                {"token": "CE1", "option_type": "CE", "strike": 22000,
                 "ltp": 100, "open_interest": 1000, "quote_age_seconds": 5},
                {"token": "PE1", "option_type": "PE", "strike": 22000,
                 "ltp": 90, "open_interest": 1100, "quote_age_seconds": 5},
            ]
            (options_dir / "BUYING_NIFTY_20261210.json").write_text(
                json.dumps({
                    "engine": "BUYING",
                    "expiry": "2026-12-10",
                    "current": {
                        "captured_at_utc": now.isoformat(),
                        "contracts": current,
                    },
                    "previous": {"contracts": previous},
                }),
                encoding="utf-8",
            )
            institutional_dir = root / "institutional"
            institutional_dir.mkdir()
            (institutional_dir / "latest.json").write_text(
                json.dumps({
                    "cash_date": "2026-12-07",
                    "cash": {
                        "FII/FPI": {"net_value_cr": 100},
                        "DII": {"net_value_cr": 50},
                    },
                    "participant_oi": {
                        "date": "2026-12-07",
                        "participants": {
                            "FII": {"index_futures_net": 1000}
                        },
                    },
                }),
                encoding="utf-8",
            )

            result = build_live_market_positioning(
                "NIFTY",
                shared_dir=root,
                institutional_file=institutional_dir / "latest.json",
                now_utc=now,
            )
            self.assertEqual(result["price_trend"], "BULLISH")
            self.assertEqual(result["vix_regime"], "NORMAL VOLATILITY")
            self.assertEqual(result["futures"]["label"], "LONG BUILD-UP")
            self.assertEqual(result["options"]["oi_bias"], "POSSIBLE PUT-WRITING PRESSURE")
            self.assertEqual(result["institutional_bias"], "BULLISH")
            self.assertEqual(result["confluence"]["status"], "BULLISH CONFIRMATION")

    def test_old_vix_and_missing_futures_return_insufficient_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            now = datetime(2026, 12, 7, 10, 30, tzinfo=timezone.utc)
            ticks = [{
                "symbol": "NIFTY",
                "exchange_timestamp": int(now.timestamp() * 1000),
                "last_traded_price": 10100,
                "closed_price": 10000,
                "volume_trade_for_the_day": 1000,
            }, {
                "symbol": "INDIA VIX",
                "exchange_timestamp": int((now.timestamp() - 600) * 1000),
                "last_traded_price": 1800,
                "closed_price": 1700,
                "volume_trade_for_the_day": 1000,
            }]
            (root / "latest_ticks.json").write_text(
                json.dumps({"ticks": ticks}), encoding="utf-8"
            )
            result = build_live_market_positioning(
                "NIFTY", shared_dir=root, institutional_file=root / "missing.json",
                now_utc=now,
            )
            self.assertEqual(result["vix_regime"], "INSUFFICIENT DATA")
            self.assertEqual(result["futures"]["label"], "INSUFFICIENT DATA")
            self.assertEqual(result["confluence"]["status"], "INSUFFICIENT DATA")


if __name__ == "__main__":
    unittest.main()
