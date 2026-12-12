import unittest
from zoneinfo import ZoneInfo

import pandas as pd

from market_structure.chart import build_market_structure_figure


IST = ZoneInfo("Asia/Kolkata")


class MarketStructureChartTests(unittest.TestCase):
    def setUp(self):
        index = pd.date_range("2026-12-08 09:15", periods=4, freq="5min", tz=IST)
        self.candles = pd.DataFrame({
            "Open": [100, 101, 102, 101],
            "High": [102, 103, 103, 104],
            "Low": [99, 100, 100, 100],
            "Close": [101, 102, 101, 103],
            "EMA_5": [100.3, 100.8, 101.1, 101.5],
            "EMA_20": [100.2, 100.7, 101.0, 101.4],
            "EMA_50": [99.8, 100.1, 100.4, 100.8],
        }, index=index)
        self.market_map = {
            "locked_for_session": True,
            "session_date": "2026-12-08",
            "cpr": {"pivot": 101, "tc": 102, "bc": 100},
            "previous_session": {"pdh": 105, "pdl": 95},
            "previous_week": {"pwh": 108, "pwl": 92},
            "zones": [{
                "kind": "SUPPORT", "low": 98, "high": 99,
                "mid": 98.5, "evidence_label": "moderate confluence",
            }],
            "consolidation_ranges": [{
                "timeframe": "5m",
                "start_time": "2026-12-08T09:15:00+05:30",
                "end_time": "2026-12-08T09:30:00+05:30",
                "low": 99, "high": 103,
                "status": "CONSOLIDATION_CANDIDATE",
            }],
            "trendlines": [{
                "timeframe": "1h", "role": "SUPPORT",
                "status": "CONFIRMED_THREE_TOUCH",
                "anchor_1": {"time": "2026-12-08T09:15:00+05:30", "price": 97},
                "anchor_2": {"time": "2026-12-08T09:30:00+05:30", "price": 98},
            }],
            "channels": [],
            "fibonacci": [{
                "retracements": [{"ratio": 0.618, "price": 100.25}],
                "extensions": [{"ratio": 1.618, "price": 112.36}],
            }],
            "swing_points": [{
                "time": "2026-12-08T09:20:00+05:30",
                "price": 99, "timeframe": "1h", "kind": "SUPPORT",
            }],
        }

    def test_renders_candles_and_locked_market_structure_layers(self):
        figure = build_market_structure_figure(self.candles, self.market_map, title="NIFTY")
        names = [trace.name for trace in figure.data]
        self.assertIn("Price", names)
        self.assertIn("EMA_5", names)
        self.assertIn("EMA_20", names)
        self.assertIn("EMA_50", names)
        self.assertIn("Confirmed swing points", names)
        self.assertTrue(any("CONFIRMED_THREE_TOUCH" in name for name in names))
        self.assertTrue(any(shape.type == "rect" for shape in figure.layout.shapes))
        self.assertTrue(any("Range candidate" in str(item.text) for item in figure.layout.annotations))
        self.assertIn("locked", figure.layout.title.text)


    def test_invalidated_trendline_is_visually_distinct(self):
        market_map = dict(self.market_map)
        market_map["trendlines"] = [{
            "timeframe": "1h", "role": "SUPPORT", "status": "INVALIDATED",
            "anchor_1": {"time": "2026-12-08T09:15:00+05:30", "price": 97},
            "anchor_2": {"time": "2026-12-08T09:30:00+05:30", "price": 98},
        }]
        figure = build_market_structure_figure(self.candles, market_map)
        line = next(trace for trace in figure.data if "INVALIDATED" in trace.name)
        self.assertEqual(line.line.dash, "dot")

    def test_fibonacci_extensions_are_opt_in_to_keep_chart_clean(self):
        default_figure = build_market_structure_figure(self.candles, self.market_map)
        extended_figure = build_market_structure_figure(
            self.candles, self.market_map, show_fibonacci_extensions=True
        )
        default_text = [item.text for item in default_figure.layout.annotations]
        extended_text = [item.text for item in extended_figure.layout.annotations]
        self.assertFalse(any("Fib ext" in str(value) for value in default_text))
        self.assertTrue(any("Fib ext 1.618" in str(value) for value in extended_text))

    def test_renders_breakout_candidate_and_confirmed_retest_markers(self):
        market_map = dict(self.market_map)
        market_map["role_reversals"] = [
            {"timeframe": "5m", "direction": "UPSIDE_BREAK", "new_role": "SUPPORT",
             "boundary": 100, "break_time": "2026-12-08T09:25:00+05:30",
             "retest_time": "2026-12-08T09:30:00+05:30",
             "status": "CONFIRMED_ROLE_REVERSAL"}
        ]
        figure = build_market_structure_figure(self.candles, market_map)
        names = [trace.name for trace in figure.data]
        self.assertTrue(any("CONFIRMED_ROLE_REVERSAL" in name for name in names))
        self.assertTrue(any("retest confirmed" in name for name in names))


    def test_elliott_overlay_is_off_by_default_and_selectable(self):
        market_map = dict(self.market_map)
        labels = []
        base = pd.Timestamp("2026-12-08 09:15", tz=IST)
        for index, (price, label) in enumerate(zip(
            [100, 110, 104, 125, 115, 132], ["0", "1", "2", "3", "4", "5"]
        )):
            stamp = base + pd.Timedelta(minutes=index * 5)
            labels.append({
                "time": stamp.isoformat(), "price": price, "wave_label": label,
                "confirmation_time": (stamp + pd.Timedelta(minutes=10)).isoformat(),
            })
        market_map["elliott_wave"] = {
            "timeframes": {
                "1d": {
                    "status": "CANDIDATE",
                    "candidates": [{"direction": "BULLISH", "labels": labels}],
                }
            }
        }
        default_figure = build_market_structure_figure(self.candles, market_map)
        visible_figure = build_market_structure_figure(
            self.candles, market_map, show_elliott_wave=True
        )
        self.assertFalse(any("Elliott" in trace.name for trace in default_figure.data))
        wave_traces = [trace for trace in visible_figure.data if "Elliott" in trace.name]
        self.assertEqual(len(wave_traces), 1)
        self.assertEqual(list(wave_traces[0].text), ["(0)", "(1)", "(2)", "(3)", "(4)", "(5)"])



    def test_zone_annotation_shows_confirmed_role_reversal(self):
        market_map = dict(self.market_map)
        market_map["zones"] = [dict(self.market_map["zones"][0])]
        market_map["zones"][0].update({
            "role_reversal_status": "CONFIRMED_ROLE_REVERSAL",
            "current_role": "RESISTANCE",
        })
        figure = build_market_structure_figure(self.candles, market_map)
        labels = [str(item.text) for item in figure.layout.annotations]
        self.assertTrue(any("SUPPORT → RESISTANCE" in label for label in labels))
        self.assertTrue(any("rgba(239,68,68" in str(shape.fillcolor) for shape in figure.layout.shapes))

    def test_renders_zone_reaction_candidate_arrows(self):
        market_map = dict(self.market_map)
        market_map["reaction_markers"] = [{
            "timeframe": "5m",
            "zone_kind": "SUPPORT",
            "time": "2026-12-08T09:25:00+05:30",
            "price": 99.0,
            "close": 101.0,
            "zone_low": 98.0,
            "zone_high": 100.0,
            "direction": "BULLISH_REJECTION",
            "status": "REACTION_CANDIDATE",
        }]
        figure = build_market_structure_figure(self.candles, market_map)
        reaction = [trace for trace in figure.data if "reaction candidate" in trace.name]
        self.assertEqual(len(reaction), 1)
        self.assertEqual(reaction[0].marker.symbol, "arrow-up")

    def test_calculates_missing_ema_5_20_50_from_close(self):
        index = pd.date_range("2026-12-08 09:15", periods=60, freq="5min", tz=IST)
        close = pd.Series([100 + i * 0.25 for i in range(60)], index=index)
        candles = pd.DataFrame({
            "Open": close - 0.1,
            "High": close + 0.5,
            "Low": close - 0.5,
            "Close": close,
        }, index=index)
        figure = build_market_structure_figure(candles, self.market_map)
        traces = {trace.name: trace for trace in figure.data}
        for name in ("EMA_5", "EMA_20", "EMA_50"):
            self.assertIn(name, traces)
            self.assertEqual(len(traces[name].y), 60)
        self.assertTrue(pd.isna(traces["EMA_50"].y[0]))
        self.assertFalse(pd.isna(traces["EMA_50"].y[-1]))


    def test_ema_context_labels_distinguish_dynamic_support_and_resistance_candidates(self):
        support_figure = build_market_structure_figure(self.candles, self.market_map)
        support_labels = [str(item.text) for item in support_figure.layout.annotations]
        self.assertTrue(any("EMA 5 · SUPPORT_CANDIDATE" in label for label in support_labels))

        bearish = self.candles.copy()
        bearish["Close"] = [99, 98, 97, 96]
        bearish["EMA_5"] = [100.0, 99.8, 99.5, 99.2]
        bearish["EMA_20"] = [101.0, 100.8, 100.5, 100.2]
        bearish["EMA_50"] = [102.0, 101.8, 101.5, 101.2]
        resistance_figure = build_market_structure_figure(bearish, self.market_map)
        resistance_labels = [str(item.text) for item in resistance_figure.layout.annotations]
        self.assertTrue(any("EMA 5 · RESISTANCE_CANDIDATE" in label for label in resistance_labels))

    def test_refuses_unlocked_map(self):
        invalid = dict(self.market_map)
        invalid["locked_for_session"] = False
        with self.assertRaisesRegex(ValueError, "locked daily market map"):
            build_market_structure_figure(self.candles, invalid)

    def test_refuses_missing_ohlc_columns(self):
        with self.assertRaisesRegex(ValueError, "Candles missing required columns"):
            build_market_structure_figure(self.candles[["Close"]], self.market_map)


if __name__ == "__main__":
    unittest.main()
