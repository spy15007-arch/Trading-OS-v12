"""Regular-session guard for NSE/BSE pre-open jobs.

The bundled calendar is curated data, not a live exchange notice feed. Keep a
verified coverage boundary and explicit, source-backed exchange corrections.
Unknown future dates fail closed until the data is reviewed and extended.
"""
from __future__ import annotations

from datetime import date, time, timedelta
from typing import Any

import pandas as pd
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SUPPORTED_EXCHANGES = {"NSE": "NSE", "BSE": "BSE"}
CALENDAR_DATA_VERIFIED_THROUGH = date(2026, 12, 31)

# The bundled calendar currently carries the NSE 15-Jan-2026 closure into its
# BSE holiday list. BSE's own 2026 equity/derivatives holiday notice does not
# list that date. Correct the BSE session and its previous-session lookup.
KNOWN_REGULAR_SESSION_OVERRIDES = {
    ("BSE", date(2026, 1, 15)): {
        "market_open_ist": "2026-01-15T09:15:00+05:30",
        "market_close_ist": "2026-01-15T15:30:00+05:30",
        "source": "BSE_2026_OFFICIAL_EQUITY_HOLIDAY_LIST",
    },
}


def _calendar_for(venue: str, calendar_factory: Any | None = None) -> Any:
    if calendar_factory is not None:
        return calendar_factory(SUPPORTED_EXCHANGES[venue])
    try:
        import pandas_market_calendars as mcal
    except ImportError as exc:
        raise RuntimeError(
            "pandas_market_calendars is required for holiday-safe map scheduling."
        ) from exc
    return mcal.get_calendar(SUPPORTED_EXCHANGES[venue])


def _validate_date_coverage(session_date: date) -> None:
    if session_date > CALENDAR_DATA_VERIFIED_THROUGH:
        raise RuntimeError(
            "Exchange calendar data is only verified through "
            f"{CALENDAR_DATA_VERIFIED_THROUGH.isoformat()}; refusing to infer "
            "a regular session beyond verified holiday/special-session coverage."
        )


def regular_session_status(
    exchange: str,
    session_date: date,
    *,
    calendar_factory: Any | None = None,
) -> dict[str, Any]:
    """Return whether the date has a normal 09:15–15:30 cash-equity session."""
    venue = str(exchange).strip().upper()
    if venue not in SUPPORTED_EXCHANGES:
        raise ValueError(f"Unsupported cash exchange calendar: {venue}")
    if session_date.weekday() >= 5:
        return {"status": "NO_SESSION", "reason": "WEEKEND", "exchange": venue}
    _validate_date_coverage(session_date)

    override = KNOWN_REGULAR_SESSION_OVERRIDES.get((venue, session_date))
    if override is not None:
        return {
            "status": "REGULAR_SESSION",
            "exchange": venue,
            "market_open_ist": override["market_open_ist"],
            "market_close_ist": override["market_close_ist"],
            "calendar_source": override["source"],
        }

    calendar = _calendar_for(venue, calendar_factory)
    schedule = calendar.schedule(
        start_date=session_date.isoformat(),
        end_date=session_date.isoformat(),
    )
    if schedule is None or schedule.empty:
        return {"status": "NO_SESSION", "reason": "EXCHANGE_HOLIDAY", "exchange": venue}

    opening = pd.Timestamp(schedule.iloc[0]["market_open"]).tz_convert(IST)
    closing = pd.Timestamp(schedule.iloc[0]["market_close"]).tz_convert(IST)
    if opening.time().replace(tzinfo=None) != time(9, 15) or closing.time().replace(tzinfo=None) != time(15, 30):
        return {
            "status": "NON_STANDARD_SESSION",
            "reason": "SPECIAL_SESSION_HOURS",
            "exchange": venue,
            "market_open_ist": opening.isoformat(),
            "market_close_ist": closing.isoformat(),
        }
    return {
        "status": "REGULAR_SESSION",
        "exchange": venue,
        "market_open_ist": opening.isoformat(),
        "market_close_ist": closing.isoformat(),
        "calendar_source": "PANDAS_MARKET_CALENDARS",
    }


def previous_regular_session(
    exchange: str,
    session_date: date,
    *,
    lookback_days: int = 14,
    calendar_factory: Any | None = None,
) -> date:
    """Resolve the prior regular session, applying verified exchange overrides."""
    venue = str(exchange).strip().upper()
    if venue not in SUPPORTED_EXCHANGES:
        raise ValueError(f"Unsupported cash exchange calendar: {venue}")
    _validate_date_coverage(session_date)
    if lookback_days < 1:
        raise ValueError("lookback_days must be positive")

    start = session_date - timedelta(days=lookback_days)
    calendar = _calendar_for(venue, calendar_factory)
    schedule = calendar.schedule(
        start_date=start.isoformat(),
        end_date=(session_date - timedelta(days=1)).isoformat(),
    )
    session_dates = set()
    if schedule is not None and not schedule.empty:
        session_dates.update(pd.Timestamp(item).date() for item in schedule.index)

    for (override_exchange, override_date), _details in KNOWN_REGULAR_SESSION_OVERRIDES.items():
        if override_exchange == venue and start <= override_date < session_date:
            session_dates.add(override_date)

    if not session_dates:
        raise RuntimeError(f"Could not resolve the previous {venue} trading session.")
    return max(session_dates)
