import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from run_angelone_feed import (
    calculate_restart_delay,
    is_cash_market_session,
    stale_worker_reason,
)

IST = ZoneInfo("Asia/Kolkata")


class FeedSupervisorTests(unittest.TestCase):
    def test_restart_backoff_grows_and_caps(self):
        self.assertEqual(calculate_restart_delay(5, 20), 10)
        self.assertEqual(calculate_restart_delay(40, 20), 60)
        self.assertEqual(calculate_restart_delay(60, 20), 60)

    def test_stable_worker_resets_backoff(self):
        self.assertEqual(calculate_restart_delay(60, 180), 5)

    def test_cash_session_detection(self):
        self.assertTrue(is_cash_market_session(datetime(2026, 12, 8, 10, 0, tzinfo=IST)))
        self.assertFalse(is_cash_market_session(datetime(2026, 12, 8, 15, 31, tzinfo=IST)))
        self.assertFalse(is_cash_market_session(datetime(2026, 12, 12, 10, 0, tzinfo=IST)))

    def test_stale_exchange_ticks_trigger_recycle_during_market(self):
        now = datetime(2026, 12, 8, 10, 5, tzinfo=IST)
        status = {
            "connection": "CONNECTED",
            "last_tick_ist": "2026-12-08T10:02:20+05:30",
            "updated_at_ist": "2026-12-08T10:04:59+05:30",
        }
        worker_started_at = datetime(2026, 12, 8, 10, 0, tzinfo=IST)
        reason = stale_worker_reason(status, now, 100.0, 300.0, worker_started_at)
        self.assertIn("No exchange ticks", reason)

    def test_no_tick_recycle_is_disabled_outside_cash_session(self):
        now = datetime(2026, 12, 8, 16, 0, tzinfo=IST)
        status = {
            "connection": "CONNECTED",
            "last_tick_ist": "2026-12-08T13:23:16+05:30",
            "updated_at_ist": "2026-12-08T13:23:15+05:30",
        }
        worker_started_at = datetime(2026, 12, 8, 13, 0, tzinfo=IST)
        self.assertIsNone(stale_worker_reason(status, now, 100.0, 300.0, worker_started_at))

    def test_previous_session_tick_gets_startup_grace(self):
        now = datetime(2026, 12, 8, 9, 17, tzinfo=IST)
        status = {
            "connection": "CONNECTED",
            "last_tick_ist": "2026-12-07T15:29:59+05:30",
            "updated_at_ist": "2026-12-08T09:16:59+05:30",
        }
        worker_started_at = datetime(2026, 12, 8, 9, 16, tzinfo=IST)
        self.assertIsNone(stale_worker_reason(status, now, 100.0, 120.0, worker_started_at))

    def test_tick_before_worker_start_does_not_trigger_immediate_recycle(self):
        now = datetime(2026, 12, 8, 10, 5, tzinfo=IST)
        status = {
            "connection": "CONNECTED",
            "last_tick_ist": "2026-12-08T10:02:20+05:30",
            "updated_at_ist": "2026-12-08T10:04:59+05:30",
        }
        worker_started_at = datetime(2026, 12, 8, 10, 4, tzinfo=IST)
        self.assertIsNone(stale_worker_reason(status, now, 100.0, 160.0, worker_started_at))

    def test_stalled_worker_heartbeat_triggers_recycle(self):
        now = datetime(2026, 12, 8, 10, 5, tzinfo=IST)
        status = {
            "connection": "RECONNECTING",
            "updated_at_ist": "2026-12-08T10:01:00+05:30",
        }
        worker_started_at = datetime(2026, 12, 8, 10, 0, tzinfo=IST)
        reason = stale_worker_reason(status, now, 0.0, 300.0, worker_started_at)
        self.assertIn("heartbeat stopped", reason)


if __name__ == "__main__":
    unittest.main()
