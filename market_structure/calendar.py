"""Regular-session guard for NSE/BSE pre-open jobs.

Calendar data is bundled with pandas_market_calendars and therefore may lag
late exchange circulars. Unknown/unsupported calendars fail closed.
"""
from __future__ import annotations

from datetime import date, time
from typing import Any

import pandas as pd
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SUPPORTED_EXCHANGES = {"NSE": "NSE", "BSE": "BSE"}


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
    if calendar_factory is None:
        try:
            import pandas_market_calendars as mcal
        except ImportError as exc:
            raise RuntimeError(
                "pandas_market_calendars is required for holiday-safe map scheduling."
            ) from exc
        calendar_factory = mcal.get_calendar

    calendar = calendar_factory(SUPPORTED_EXCHANGES[venue])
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
    }
