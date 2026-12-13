"""Rate-limited, cached Angel One daily candles for the after-hours equity radar.

This module is REST-only and read-only. It never opens a WebSocket or calls
order APIs. Historical requests are paced to remain within Angel One's
published 2 requests/second and 40 requests/minute limits.
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
OHLCV = ("Open", "High", "Low", "Close", "Volume")
DEFAULT_CACHE_DIR = Path.home() / ".trading_intelligence" / "angelone_eod"
# Use a conservative 30 requests/minute target to leave headroom for other
# read-only SmartAPI consumers sharing the same client/API quota.
DEFAULT_MIN_REQUEST_INTERVAL_SECONDS = 2.0
RATE_LIMIT_RETRY_DELAYS_SECONDS = (60.0, 120.0, 180.0)
INITIAL_LOOKBACK_DAYS = 730
INCREMENTAL_OVERLAP_DAYS = 10
MINIMUM_HISTORY_BARS = 220


def normalize_candles(rows: Any) -> pd.DataFrame:
    """Convert SmartAPI [timestamp, O, H, L, C, volume] rows to validated OHLCV."""
    if not isinstance(rows, list) or not rows:
        return pd.DataFrame(columns=list(OHLCV))

    frame = pd.DataFrame(rows)
    if frame.shape[1] < 6:
        return pd.DataFrame(columns=list(OHLCV))
    frame = frame.iloc[:, :6].copy()
    frame.columns = ["Timestamp", *OHLCV]
    stamps = pd.to_datetime(frame.pop("Timestamp"), errors="coerce")
    if getattr(stamps.dt, "tz", None) is not None:
        stamps = stamps.dt.tz_convert(IST).dt.normalize().dt.tz_localize(None)
    else:
        stamps = stamps.dt.normalize()
    frame.index = pd.DatetimeIndex(stamps, name="Date")
    frame = frame.loc[frame.index.notna()]

    for column in OHLCV:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.replace([float("inf"), float("-inf")], float("nan"))
    frame = frame.dropna(subset=list(OHLCV))
    frame = frame[
        (frame["Open"] > 0)
        & (frame["High"] > 0)
        & (frame["Low"] > 0)
        & (frame["Close"] > 0)
        & (frame["Volume"] >= 0)
        & (frame["High"] >= frame[["Open", "Close", "Low"]].max(axis=1))
        & (frame["Low"] <= frame[["Open", "Close", "High"]].min(axis=1))
    ]
    frame = frame.sort_index()
    frame = frame.loc[~frame.index.duplicated(keep="last")]
    return frame.loc[:, list(OHLCV)]


class AngelOneDailyHistoryClient:
    """Fetch and persist one NSE daily history per symbol, with incremental updates."""

    def __init__(
        self,
        api: Any,
        *,
        cache_dir: str | Path | None = None,
        min_request_interval_seconds: float = DEFAULT_MIN_REQUEST_INTERVAL_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if api is None or not callable(getattr(api, "getCandleData", None)):
            raise TypeError("api must expose SmartAPI getCandleData().")
        if min_request_interval_seconds < 1.5:
            raise ValueError("Historical requests must be at least 1.5 seconds apart (40/minute).")
        self.api = api
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = float(min_request_interval_seconds)
        self.sleep = sleep
        self.monotonic = monotonic
        self._last_request_at: float | None = None
        self.request_count = 0

    def _cache_path(self, symbol: str, token: str) -> Path:
        safe_symbol = re.sub(r"[^A-Z0-9_-]", "_", str(symbol).upper().replace(".NS", ""))
        return self.cache_dir / f"{safe_symbol}_{str(token)}_1d.csv"

    def read_cache(self, symbol: str, token: str) -> pd.DataFrame:
        path = self._cache_path(symbol, token)
        if not path.is_file():
            return pd.DataFrame(columns=list(OHLCV))
        try:
            frame = pd.read_csv(path, index_col=0, parse_dates=True)
            frame.index = pd.DatetimeIndex(pd.to_datetime(frame.index, errors="coerce"), name="Date")
            for column in OHLCV:
                frame[column] = pd.to_numeric(frame[column], errors="coerce")
            if not all(column in frame.columns for column in OHLCV):
                return pd.DataFrame(columns=list(OHLCV))
            frame = frame.loc[:, list(OHLCV)].dropna().sort_index()
            frame = frame.loc[~frame.index.duplicated(keep="last")]
            return frame
        except (OSError, ValueError, pd.errors.ParserError):
            return pd.DataFrame(columns=list(OHLCV))

    def _write_cache(self, symbol: str, token: str, frame: pd.DataFrame) -> None:
        path = self._cache_path(symbol, token)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        frame.to_csv(temporary, index=True, index_label="Date")
        temporary.replace(path)

    def _pace(self) -> None:
        if self._last_request_at is not None:
            elapsed = self.monotonic() - self._last_request_at
            remaining = self.min_interval - elapsed
            if remaining > 0:
                self.sleep(remaining)
        self._last_request_at = self.monotonic()
        self.request_count += 1

    @staticmethod
    def _is_rate_limit_error(message: str) -> bool:
        text = str(message).lower()
        return any(token in text for token in ("403", "rate", "access denied", "ab1021", "too many requests"))

    def _request_candles(self, token: str, start_date: date, end_date: date) -> pd.DataFrame:
        params = {
            "exchange": "NSE",
            "symboltoken": str(token),
            "interval": "ONE_DAY",
            "fromdate": f"{start_date.isoformat()} 09:15",
            "todate": f"{end_date.isoformat()} 15:30",
        }
        retry_delays = RATE_LIMIT_RETRY_DELAYS_SECONDS
        for attempt in range(len(retry_delays) + 1):
            self._pace()
            try:
                response = self.api.getCandleData(params)
            except Exception as exc:
                if self._is_rate_limit_error(exc) and attempt < len(retry_delays):
                    delay = retry_delays[attempt]
                    self.sleep(delay)
                    continue
                raise

            if not isinstance(response, dict) or response.get("status") is not True:
                message = (
                    response.get("message", "Unknown historical API response")
                    if isinstance(response, dict) else "Invalid historical API response"
                )
                code = response.get("errorcode", "") if isinstance(response, dict) else ""
                message = f"{message} {code}".strip()
                if self._is_rate_limit_error(message) and attempt < len(retry_delays):
                    self.sleep(retry_delays[attempt])
                    continue
                raise RuntimeError(f"Angel One historical candle request failed: {message}")

            return normalize_candles(response.get("data"))

        raise RuntimeError("Angel One historical candle request failed after rate-limit backoff.")

    def fetch_history(
        self,
        symbol: str,
        token: str,
        *,
        target_date: date | None = None,
        force_refresh: bool = False,
        as_of: datetime | None = None,
    ) -> tuple[pd.DataFrame, str]:
        """Return cached+fresh history and a source label.

        A symbol already cached through target_date costs no API request. The
        initial load requests two calendar years; subsequent loads overlap the
        last ten days to safely repair any incomplete final daily candle.
        """
        current = as_of or datetime.now(IST)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware.")
        current = current.astimezone(IST)
        cache = self.read_cache(symbol, token)
        if target_date is not None and not cache.empty:
            cache = cache.loc[cache.index.date <= target_date]
        cached_last = cache.index[-1].date() if not cache.empty else None

        if (
            not force_refresh
            and target_date is not None
            and cached_last is not None
            and cached_last >= target_date
        ):
            # A current but short IPO/history cache is still a useful cache hit.
            # Reuse it for this data date; retry it on the next target session,
            # rather than redownloading the same short history on every rerun.
            if len(cache) >= MINIMUM_HISTORY_BARS:
                return cache, "CACHE_CURRENT"
            return cache, "CACHE_INSUFFICIENT_CURRENT"

        if cached_last is None:
            start_date = current.date() - timedelta(days=INITIAL_LOOKBACK_DAYS)
        else:
            start_date = max(
                current.date() - timedelta(days=INITIAL_LOOKBACK_DAYS),
                cached_last - timedelta(days=INCREMENTAL_OVERLAP_DAYS),
            )
        end_date = target_date or current.date()
        if end_date < start_date:
            return cache, "CACHE_ONLY"

        fresh = self._request_candles(str(token), start_date, end_date)
        if fresh.empty:
            return cache, "CACHE_STALE" if not cache.empty else "NO_DATA"

        merged = pd.concat([cache, fresh]).sort_index()
        merged = merged.loc[~merged.index.duplicated(keep="last")]
        if target_date is not None:
            merged = merged.loc[merged.index.date <= target_date]
        if not merged.empty:
            self._write_cache(symbol, token, merged)
        return merged, "ANGELONE_HISTORICAL" if not fresh.empty else "CACHE_STALE"
