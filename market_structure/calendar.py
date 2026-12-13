"""Regular-session guard for NSE/BSE pre-open jobs.

The bundled calendar is curated data, not a live exchange notice feed.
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
        for session_label, row in schedule.iterrows():
            opening = pd.Timestamp(row["market_open"]).tz_convert(IST)
            closing = pd.Timestamp(row["market_close"]).tz_convert(IST)
            # The reference map is defined against the regular cash session.
            # Exclude Muhurat/other special-hours sessions from prior-day levels.
            if (
                opening.time().replace(tzinfo=None) == time(9, 15)
                and closing.time().replace(tzinfo=None) == time(15, 30)
            ):
                session_dates.add(pd.Timestamp(session_label).date())

    if not session_dates:
        raise RuntimeError(
            f"Could not resolve a previous regular {venue} cash-equity session."
        )
    return max(session_dates)
