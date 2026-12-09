import unittest
from datetime import date

import pandas as pd

from market_structure.calendar import previous_regular_session, regular_session_status


class FakeCalendar:
    def __init__(self, schedule):
        self._schedule = schedule

    def schedule(self, **kwargs):
        return self._schedule


class MarketCalendarTests(unittest.TestCase):
    def factory_for(self, schedule):
        return lambda name: FakeCalendar(schedule)

    def test_weekend_skips_without_calendar_lookup(self):
        result = regular_session_status(
            "NSE", date(2026, 12, 12),
            calendar_factory=lambda _: self.fail("weekend should not query calendar"),
        )
        self.assertEqual(result["reason"], "WEEKEND")

    def test_exchange_holiday_is_not_a_session(self):
        result = regular_session_status(
            "NSE", date(2026, 12, 8),
            calendar_factory=self.factory_for(pd.DataFrame()),
        )
        self.assertEqual(result["reason"], "EXCHANGE_HOLIDAY")

    def test_normal_session_is_accepted(self):
        schedule = pd.DataFrame([{
            "market_open": pd.Timestamp("2026-12-08 03:45:00", tz="UTC"),
            "market_close": pd.Timestamp("2026-12-08 10:00:00", tz="UTC"),
        }])
        result = regular_session_status(
            "NSE", date(2026, 12, 8), calendar_factory=self.factory_for(schedule)
        )
        self.assertEqual(result["status"], "REGULAR_SESSION")

    def test_special_hours_fail_closed(self):
        schedule = pd.DataFrame([{
            "market_open": pd.Timestamp("2026-12-08 12:30:00", tz="UTC"),
            "market_close": pd.Timestamp("2026-12-08 14:00:00", tz="UTC"),
        }])
        result = regular_session_status(
            "BSE", date(2026, 12, 8), calendar_factory=self.factory_for(schedule)
        )
        self.assertEqual(result["status"], "NON_STANDARD_SESSION")


    def test_nse_2026_municipal_election_holiday_is_exchange_specific(self):
        result = regular_session_status("NSE", date(2026, 1, 15))
        self.assertEqual(result["status"], "NO_SESSION")
        self.assertEqual(result["reason"], "EXCHANGE_HOLIDAY")

    def test_bse_2026_municipal_election_holiday_is_recognized(self):
        result = regular_session_status("BSE", date(2026, 1, 15))
        self.assertEqual(result["status"], "NO_SESSION")
        self.assertEqual(result["reason"], "EXCHANGE_HOLIDAY")

    def test_bse_previous_session_resolver_skips_january_15_holiday(self):
        self.assertEqual(
            previous_regular_session("BSE", date(2026, 1, 16)),
            date(2026, 1, 14),
        )

    def test_calendar_fails_closed_beyond_verified_coverage(self):
        with self.assertRaisesRegex(RuntimeError, "only verified through"):
            regular_session_status("NSE", date(2027, 1, 4))

    def test_unknown_exchange_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            regular_session_status("NFO", date(2026, 12, 8))


if __name__ == "__main__":
    unittest.main()


def test_installed_exchange_calendars_recognize_normal_nse_and_bse_sessions():
    for exchange in ("NSE", "BSE"):
        result = regular_session_status(exchange, date(2026, 12, 8))
        assert result["status"] == "REGULAR_SESSION"


def test_installed_exchange_calendars_recognize_christmas_holiday():
    for exchange in ("NSE", "BSE"):
        result = regular_session_status(exchange, date(2026, 12, 25))
        assert result["status"] == "NO_SESSION"

def test_previous_regular_session_skips_special_hours_session():
    schedule = pd.DataFrame(
        [
            {
                "market_open": pd.Timestamp("2026-12-07 03:45:00", tz="UTC"),
                "market_close": pd.Timestamp("2026-12-07 10:00:00", tz="UTC"),
            },
            {
                "market_open": pd.Timestamp("2026-12-08 12:30:00", tz="UTC"),
                "market_close": pd.Timestamp("2026-12-08 14:00:00", tz="UTC"),
            },
        ],
        index=pd.to_datetime(["2026-12-07", "2026-12-08"]),
    )
    assert previous_regular_session(
        "NSE", date(2026, 12, 9), calendar_factory=lambda _: FakeCalendar(schedule)
    ) == date(2026, 12, 7)

