import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from scanner.live.candles import CandleBuilder

IST = ZoneInfo("Asia/Kolkata")


def tick(token, timestamp, price_rupees, day_volume, last_quantity=1):
    stamp = datetime.fromisoformat(timestamp).replace(tzinfo=IST)
    return {
        "token": token,
        "exchange_timestamp": int(stamp.timestamp() * 1000),
        "last_traded_price": int(price_rupees * 100),
        "volume_trade_for_the_day": day_volume,
        "last_traded_quantity": last_quantity,
    }


class LiveCandleTests(unittest.TestCase):
    def setUp(self):
        self.builder = CandleBuilder({"123": "ABC.NS"})

    def test_builds_five_minute_ohlcv_and_uses_volume_deltas(self):
        self.assertTrue(self.builder.process_tick(tick("123", "2026-12-07T09:16:00", 100, 10, 2)))
        self.assertTrue(self.builder.process_tick(tick("123", "2026-12-07T09:18:00", 101, 25, 3)))
        frame = self.builder.to_frame()
        self.assertEqual(len(frame), 1)
        row = frame.iloc[0]
        self.assertEqual(row["open"], 100)
        self.assertEqual(row["high"], 101)
        self.assertEqual(row["low"], 100)
        self.assertEqual(row["close"], 101)
        self.assertEqual(row["volume"], 25)
        self.assertEqual(row["volume_quality"], "FIRST_BUCKET_CUMULATIVE_FROM_OPEN")

    def test_separates_ticks_at_five_minute_boundary(self):
        self.builder.process_tick(tick("123", "2026-12-07T09:19:59", 100, 10, 1))
        self.builder.process_tick(tick("123", "2026-12-07T09:20:01", 102, 15, 1))
        frame = self.builder.to_frame()
        self.assertEqual(len(frame), 2)
        self.assertEqual(frame.iloc[0]["close"], 100)
        self.assertEqual(frame.iloc[1]["open"], 102)

    def test_completed_filter_excludes_open_candle(self):
        self.builder.process_tick(tick("123", "2026-12-07T09:21:00", 100, 10, 1))
        cutoff = datetime(2026, 12, 7, 9, 25, tzinfo=IST)
        self.assertEqual(len(self.builder.to_frame(completed_before=cutoff)), 1)
        cutoff = datetime(2026, 12, 7, 9, 24, 59, tzinfo=IST)
        self.assertTrue(self.builder.to_frame(completed_before=cutoff).empty)

    def test_ignores_out_of_order_tick(self):
        self.builder.process_tick(tick("123", "2026-12-07T09:21:00", 100, 10, 1))
        self.assertFalse(self.builder.process_tick(tick("123", "2026-12-07T09:20:00", 99, 9, 1)))
        self.assertEqual(len(self.builder.to_frame()), 1)
        self.assertEqual(self.builder.to_frame().iloc[0]["close"], 100)

    def test_status_reports_recent_tick_and_age(self):
        self.builder.process_tick(tick("123", "2026-12-07T09:18:00", 100, 10, 1))
        status = self.builder.status(
            as_of=datetime(2026, 12, 7, 9, 19, tzinfo=IST)
        )
        self.assertEqual(status["status"], "RECEIVING")
        self.assertEqual(status["last_tick_age_seconds"], 60.0)

    def test_status_marks_old_ticks_stale(self):
        self.builder.process_tick(tick("123", "2026-12-07T09:18:00", 100, 10, 1))
        status = self.builder.status(
            as_of=datetime(2026, 12, 7, 9, 22, 1, tzinfo=IST)
        )
        self.assertEqual(status["status"], "STALE")
        self.assertEqual(status["last_tick_age_seconds"], 241.0)

    def test_status_waits_when_no_ticks_have_arrived(self):
        status = self.builder.status(
            as_of=datetime(2026, 12, 7, 9, 20, tzinfo=IST)
        )
        self.assertEqual(status["status"], "WAITING_FOR_TICKS")
        self.assertIsNone(status["last_tick_age_seconds"])

    def test_status_rejects_naive_as_of(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            self.builder.status(as_of=datetime(2026, 12, 7, 10, 0))

    def test_rejects_naive_completion_cutoff(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            self.builder.to_frame(completed_before=datetime(2026, 12, 7, 10, 0))

    def test_counter_reset_does_not_create_negative_volume(self):
        self.builder.process_tick(tick("123", "2026-12-07T09:21:00", 100, 100, 1))
        self.builder.process_tick(tick("123", "2026-12-07T09:22:00", 101, 5, 1))
        row = self.builder.to_frame().iloc[0]
        self.assertEqual(row["volume"], 1)
        self.assertEqual(row["volume_quality"], "COUNTER_RESET_REBASE")


if __name__ == "__main__":
    unittest.main()
