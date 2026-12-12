"""Validated read-only loader for today's shared index spot candle file."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
SUPPORTED_INDEXES = frozenset({"NIFTY", "BANKNIFTY", "SENSEX"})
REQUIRED_COLUMNS = {
    "symbol", "token", "timestamp", "open", "high", "low", "close",
    "volume", "last_tick_ist",
}


def read_live_index_candles(
    path: str | Path,
    symbol: str,
    session_date: date,
    as_of: datetime,
    *,
    stale_after_seconds: int = 120,
    expected_token: str | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Read completed, validated 5m candles and report tick freshness separately."""
    underlying = str(symbol).strip().upper()
    if underlying not in SUPPORTED_INDEXES:
        raise ValueError(f"Unsupported index chart underlying: {underlying}")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("Chart as_of must be timezone-aware.")
    if stale_after_seconds <= 0:
        raise ValueError("stale_after_seconds must be positive.")
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Today's index candle file is missing: {source}")
    try:
        frame = pd.read_csv(source)
    except (OSError, pd.errors.ParserError, UnicodeDecodeError) as exc:
        raise ValueError(f"Index candle file could not be read: {type(exc).__name__}") from exc
    missing = REQUIRED_COLUMNS.difference(frame.columns)
    if missing:
        raise ValueError("Index candle file is missing columns: " + ", ".join(sorted(missing)))
    frame = frame.loc[frame["symbol"].astype(str).str.upper() == underlying].copy()
    if frame.empty:
        raise ValueError(f"No {underlying} candles are present in today's shared index file.")
    if expected_token is not None:
        token = str(expected_token).strip()
        if not token.isdigit():
            raise ValueError("Expected index token must be numeric.")
        observed_tokens = set(frame["token"].astype(str).str.strip())
        if observed_tokens != {token}:
            raise ValueError(
                f"{underlying} candle token does not match the current Angel One instrument-master mapping."
            )
    # Reject naive source timestamps rather than silently interpreting them as UTC.
    for column in ("timestamp", "last_tick_ist"):
        parsed = [pd.Timestamp(value) for value in frame[column]]
        if any(value.tzinfo is None or value.utcoffset() is None for value in parsed):
            raise ValueError(f"Index candle {column} values must include an explicit timezone.")
        frame[column] = pd.DatetimeIndex(pd.to_datetime(parsed, errors="coerce", utc=True)).tz_convert(IST)
    if frame["timestamp"].isna().any() or frame["last_tick_ist"].isna().any():
        raise ValueError("Index candle file contains invalid or timezone-naive timestamps.")
    if not frame["token"].astype(str).str.fullmatch(r"\d+").all():
        raise ValueError("Index candle file contains an invalid instrument token.")
    for column in ("open", "high", "low", "close", "volume"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if frame[["open", "high", "low", "close", "volume"]].isna().any().any():
        raise ValueError("Index candle file contains missing or non-numeric OHLCV values.")
    if (frame[["open", "high", "low", "close"]] <= 0).any().any() or (frame["volume"] < 0).any():
        raise ValueError("Index candle file contains non-positive prices or negative volume.")
    if (
        (frame["high"] < frame[["open", "low", "close"]].max(axis=1)).any()
        or (frame["low"] > frame[["open", "high", "close"]].min(axis=1)).any()
    ):
        raise ValueError("Index candle file contains invalid OHLC relationships.")

    local_now = as_of.astimezone(IST)
    frame = frame.loc[frame["timestamp"].dt.date == session_date].copy()
    if frame.empty:
        raise ValueError(f"No {underlying} candles exist for session {session_date.isoformat()}.")
    frame = frame.loc[
        (frame["timestamp"].dt.time >= time(9, 15))
        & (frame["timestamp"].dt.time <= time(15, 25))
    ].copy()
    if frame.empty:
        raise ValueError("No regular-session index candles are available.")
    aligned = (
        (frame["timestamp"].dt.minute % 5 == 0)
        & (frame["timestamp"].dt.second == 0)
    )
    if not aligned.all():
        raise ValueError("Index candle timestamps are not aligned to 5-minute boundaries.")
    if frame["timestamp"].duplicated().any():
        raise ValueError("Duplicate 5-minute index candle timestamps detected.")
    if (frame["last_tick_ist"] < frame["timestamp"]).any() or (
        frame["last_tick_ist"] >= frame["timestamp"] + pd.Timedelta(minutes=5)
    ).any():
        raise ValueError("Index candle last-tick timestamp falls outside its 5-minute bucket.")
    # Use all validated buckets, including the current forming bucket, to
    # assess feed freshness. Only completed buckets are passed to the chart.
    latest_tick = frame["last_tick_ist"].max()
    frame = frame.loc[
        frame["timestamp"] + pd.Timedelta(minutes=5) <= pd.Timestamp(local_now)
    ].copy()
    if frame.empty:
        raise ValueError("No completed 5-minute index candles are available yet.")
    frame = frame.sort_values("timestamp")
    last_tick = latest_tick
    age = (pd.Timestamp(local_now) - last_tick).total_seconds()
    if age < -5:
        raise ValueError("Latest index candle timestamp is ahead of the local clock.")
    result = frame.set_index("timestamp")[["open", "high", "low", "close", "volume"]].rename(
        columns={
            "open": "Open", "high": "High", "low": "Low",
            "close": "Close", "volume": "Volume",
        }
    )
    result.index.name = "Datetime"
    return result, {
        "status": "FRESH" if age <= stale_after_seconds else "STALE",
        "last_tick_ist": last_tick.isoformat(),
        "last_tick_age_seconds": round(age, 1),
        "completed_candles": len(result),
        "session_date": session_date.isoformat(),
        "interval_minutes": 5,
    }
