"""Read-only Angel One historical index candles for the daily market-structure map.

Native SmartAPI intervals are fetched only for supported index tokens. The
4-hour frame is derived from validated 1-hour bars; no synthetic live bars
or unnecessary 20-minute timeframe are created.
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta, time as clock_time
from pathlib import Path
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo

import pandas as pd

from market_structure.calendar import previous_regular_session, regular_session_status

IST = ZoneInfo("Asia/Kolkata")
OHLCV = ("Open", "High", "Low", "Close", "Volume")
SUPPORTED_INDEXES = frozenset({"NIFTY", "BANKNIFTY", "SENSEX"})
# SmartAPI native interval -> timeframe and expected bar duration.
NATIVE = {
    "1d": ("ONE_DAY", 1440, 730),
    "1h": ("ONE_HOUR", 60, 365),
    "15m": ("FIFTEEN_MINUTE", 15, 100),
    "5m": ("FIVE_MINUTE", 5, 100),
}


def normalize_index_candles(rows: Any) -> pd.DataFrame:
    """Normalize SmartAPI candle rows while preserving IST intraday timestamps."""
    if not isinstance(rows, list) or not rows:
        return pd.DataFrame(columns=list(OHLCV))
    frame = pd.DataFrame(rows)
    if frame.shape[1] < 6:
        return pd.DataFrame(columns=list(OHLCV))
    frame = frame.iloc[:, :6].copy()
    frame.columns = ["Timestamp", *OHLCV]
    stamps = pd.to_datetime(frame.pop("Timestamp"), errors="coerce")
    if stamps.dt.tz is None:
        stamps = stamps.dt.tz_localize(IST, ambiguous="NaT", nonexistent="NaT")
    else:
        stamps = stamps.dt.tz_convert(IST)
    # Detect conflicting rows before OHLC filtering; otherwise an invalid
    # duplicate could be dropped and the remaining row accepted silently.
    valid_stamps = stamps.dropna()
    if valid_stamps.duplicated().any():
        raise ValueError("Duplicate historical candle timestamps detected.")
    frame.index = pd.DatetimeIndex(stamps, name="Datetime")
    frame = frame.loc[frame.index.notna()]
    for column in OHLCV:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.replace([float("inf"), float("-inf")], float("nan"))
    frame = frame.dropna(subset=list(OHLCV))
    valid = (
        (frame[list(OHLCV[:4])] > 0).all(axis=1)
        & (frame["Volume"] >= 0)
        & (frame["High"] >= frame[["Open", "Close", "Low"]].max(axis=1))
        & (frame["Low"] <= frame[["Open", "Close", "High"]].min(axis=1))
    )
    frame = frame.loc[valid].sort_index()
    if frame.index.has_duplicates:
        raise ValueError("Duplicate historical candle timestamps detected.")
    return frame.loc[:, list(OHLCV)]


def _previous_exchange_session(exchange: str, session_date: date) -> date:
    """Resolve the immediately preceding exchange session, including overrides."""
    return previous_regular_session(exchange, session_date)


def _expected_regular_session_starts(session_date: date) -> dict[str, pd.DatetimeIndex]:
    """Expected opening timestamps for each complete regular-session interval."""
    opening = pd.Timestamp(datetime.combine(session_date, clock_time(9, 15))).tz_localize(IST)
    return {
        "1h": pd.date_range(opening, periods=6, freq="1h"),
        "15m": pd.date_range(opening, periods=25, freq="15min"),
        "5m": pd.date_range(opening, periods=75, freq="5min"),
    }


def _resample(frame: pd.DataFrame, rule: str, *, offset: str = "9h15min") -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame(columns=list(OHLCV), index=pd.DatetimeIndex([], tz=IST))
    # Resample each exchange session independently. A single continuous resample
    # can otherwise carry a bucket across the overnight gap and combine two days.
    sessions = []
    for _, session in frame.groupby(frame.index.date, sort=True):
        result = session.resample(
            rule, origin="start_day", offset=offset, label="left", closed="left"
        ).agg({
            "Open": "first", "High": "max", "Low": "min",
            "Close": "last", "Volume": "sum",
        })
        result = result.dropna(subset=["Open", "High", "Low", "Close"])
        if not result.empty:
            # A resample label alone does not prove that the whole 4-hour
            # interval was observed. Require every expected hourly source bar
            # at its exact session-aligned timestamp; otherwise a partial
            # bucket could masquerade as a completed 4-hour candle.
            interval = pd.Timedelta(rule)
            source_step = pd.Timedelta(hours=1)
            expected_count = int(interval / source_step)
            complete_labels = []
            for label in result.index:
                expected = pd.date_range(label, periods=expected_count, freq=source_step)
                observed = session.loc[
                    (session.index >= label) & (session.index < label + interval)
                ].index
                if expected.equals(observed):
                    complete_labels.append(label)
            result = result.loc[complete_labels]
            if not result.empty:
                sessions.append(result.loc[:, list(OHLCV)])
    if not sessions:
        return pd.DataFrame(columns=list(OHLCV), index=pd.DatetimeIndex([], tz=IST))
    return pd.concat(sessions).sort_index()


class AngelOneIndexHistoryClient:
    """Paced, cached, read-only historical candles for NIFTY/BANKNIFTY/SENSEX."""

    def __init__(
        self,
        api: Any,
        *,
        token_symbols: Mapping[str, str],
        previous_session_resolver: Callable[[str, date], date] = _previous_exchange_session,
        cache_dir: str | Path | None = None,
        min_request_interval_seconds: float = 1.5,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if api is None or not callable(getattr(api, "getCandleData", None)):
            raise TypeError("api must expose SmartAPI getCandleData().")
        if min_request_interval_seconds < 1.5:
            raise ValueError("Historical requests must be at least 1.5 seconds apart.")
        if not token_symbols:
            raise ValueError("A verified Angel One instrument-master token map is required.")
        self.token_symbols = {
            str(token).strip(): str(name).strip().upper()
            for token, name in token_symbols.items()
        }
        if any(not token.isdigit() for token in self.token_symbols):
            raise ValueError("Instrument-master token map contains a non-numeric token.")
        self.previous_session_resolver = previous_session_resolver
        self.api = api
        self.cache_dir = Path(cache_dir) if cache_dir else (
            Path.home() / ".trading_intelligence" / "angelone_index_history"
        )
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = float(min_request_interval_seconds)
        self.sleep, self.monotonic = sleep, monotonic
        self._last_request_at: float | None = None
        self.request_count = 0

    @staticmethod
    def _identity(symbol: str, exchange: str, token: str) -> tuple[str, str, str]:
        underlying = str(symbol).strip().upper()
        venue = str(exchange).strip().upper()
        token = str(token).strip()
        if underlying not in SUPPORTED_INDEXES:
            raise ValueError(f"Unsupported index underlying: {underlying}")
        expected = "BSE" if underlying == "SENSEX" else "NSE"
        if venue != expected or not token.isdigit():
            raise ValueError("Index exchange/token does not match the supported underlying.")
        return underlying, venue, token

    def _cache_path(self, symbol: str, token: str, timeframe: str) -> Path:
        safe = re.sub(r"[^A-Z0-9_-]", "_", symbol)
        return self.cache_dir / f"{safe}_{token}_{timeframe}.csv"

    def _read_cache(self, path: Path) -> pd.DataFrame:
        if not path.is_file():
            return pd.DataFrame(columns=list(OHLCV))
        try:
            frame = pd.read_csv(path, index_col=0, parse_dates=True)
            frame.index = pd.DatetimeIndex(pd.to_datetime(frame.index, errors="coerce"))
            if frame.index.tz is None:
                frame.index = frame.index.tz_localize(IST)
            else:
                frame.index = frame.index.tz_convert(IST)
            if not set(OHLCV).issubset(frame.columns):
                return pd.DataFrame(columns=list(OHLCV))
            return normalize_index_candles([
                [stamp.isoformat(), *row]
                for stamp, row in zip(frame.index, frame.loc[:, list(OHLCV)].itertuples(index=False, name=None))
            ])
        except (OSError, ValueError, pd.errors.ParserError):
            return pd.DataFrame(columns=list(OHLCV))

    def _write_cache(self, path: Path, frame: pd.DataFrame) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        frame.to_csv(temp, index=True, index_label="Datetime")
        temp.replace(path)

    def _request(self, exchange: str, token: str, interval: str, start: date, end: date) -> pd.DataFrame:
        if self._last_request_at is not None:
            wait = self.min_interval - (self.monotonic() - self._last_request_at)
            if wait > 0:
                self.sleep(wait)
        self._last_request_at = self.monotonic()
        self.request_count += 1
        response = self.api.getCandleData({
            "exchange": exchange, "symboltoken": token, "interval": interval,
            "fromdate": f"{start.isoformat()} 09:15",
            "todate": f"{end.isoformat()} 15:30",
        })
        if not isinstance(response, dict) or response.get("status") is not True:
            message = response.get("message", "invalid response") if isinstance(response, dict) else "invalid response"
            code = response.get("errorcode", "") if isinstance(response, dict) else ""
            raise RuntimeError(f"Angel One index history request failed: {message} {code}".strip())
        return normalize_index_candles(response.get("data"))

    def fetch_timeframes(
        self,
        symbol: str,
        exchange: str,
        token: str,
        *,
        session_date: date,
        as_of: datetime,
        force_refresh: bool = False,
    ) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
        """Return completed bars strictly before the session date and source labels."""
        underlying, venue, instrument = self._identity(symbol, exchange, token)
        if self.token_symbols.get(instrument) != underlying:
            raise ValueError("Index token does not resolve to the requested underlying in the instrument master.")
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware.")
        local_as_of = as_of.astimezone(IST)
        if local_as_of.date() != session_date or local_as_of.time() >= clock_time(9, 15):
            raise ValueError("Historical map preparation must run on session date before 09:15 IST.")
        expected_previous_session = self.previous_session_resolver(venue, session_date)
        if not isinstance(expected_previous_session, date) or expected_previous_session >= session_date:
            raise ValueError("Previous-session resolver returned an invalid exchange date.")
        native_frames: dict[str, pd.DataFrame] = {}
        sources: dict[str, str] = {}
        pending_cache_writes: list[tuple[Path, pd.DataFrame]] = []
        expected_session_starts = _expected_regular_session_starts(expected_previous_session)
        for timeframe, (interval, _minutes, lookback) in NATIVE.items():
            path = self._cache_path(underlying, instrument, timeframe)
            cached = self._read_cache(path)
            cached = cached.loc[[stamp.date() < session_date for stamp in cached.index]]
            cached_session_complete = True
            if timeframe in expected_session_starts:
                cached_session = cached.loc[
                    [stamp.date() == expected_previous_session for stamp in cached.index]
                ]
                cached_session_complete = pd.DatetimeIndex(cached_session.index).equals(
                    expected_session_starts[timeframe]
                )
            minimum_cached_bars = {"1d": 20, "1h": 80, "15m": 20, "5m": 20}[timeframe]
            cached_has_depth = len(cached) >= minimum_cached_bars
            if timeframe == "1h" and cached_has_depth:
                cached_has_depth = len(_resample(cached, "4h")) >= 20
            needs_fetch = (
                force_refresh or cached.empty or not cached_has_depth
                or cached.index[-1].date() < expected_previous_session
                or not cached_session_complete
            )
            if needs_fetch:
                fresh = self._request(
                    venue, instrument, interval,
                    session_date - timedelta(days=lookback), session_date - timedelta(days=1),
                )
                fresh = fresh.loc[[stamp.date() < session_date for stamp in fresh.index]]
                merged = pd.concat([cached, fresh]).sort_index()
                merged = merged.loc[~merged.index.duplicated(keep="last")]
                if merged.empty or merged.index[-1].date() != expected_previous_session:
                    raise RuntimeError(
                        f"Stale {timeframe} history for {underlying}: expected latest candle "
                        f"on {expected_previous_session.isoformat()}."
                    )
                pending_cache_writes.append((path, merged))
                native_frames[timeframe] = merged
                fresh_is_current = not fresh.empty and fresh.index[-1].date() == expected_previous_session
                sources[timeframe] = "ANGELONE_HISTORICAL" if fresh_is_current else "CACHE_CURRENT"
            else:
                native_frames[timeframe] = cached
                sources[timeframe] = "CACHE_CURRENT"

        # Derived intervals use completed native bars only; never forward-fill gaps.
        native_frames["4h"] = _resample(native_frames["1h"], "4h")
        sources["4h"] = "DERIVED_FROM_1H"
        # Remove any incomplete bars according to their interval end timestamp.
        durations = {"1d": 1440, "4h": 240, "1h": 60, "15m": 15, "5m": 5}
        for timeframe, frame in native_frames.items():
            minutes = durations[timeframe]
            ends = frame.index + pd.to_timedelta(minutes, unit="min")
            # Daily bars are date-labelled by SmartAPI at midnight; prior sessions are complete.
            if timeframe == "1d":
                complete = [stamp.date() < session_date for stamp in frame.index]
            else:
                # Reject partial final-session aggregates (e.g. 4h bars
                # whose nominal interval would extend beyond 15:30 IST).
                close_times = [
                    pd.Timestamp.combine(stamp.date(), clock_time(15, 30)).tz_localize(IST)
                    for stamp in frame.index
                ]
                complete = [
                    end <= local_as_of and end <= close_at
                    for end, close_at in zip(ends, close_times)
                ]
            native_frames[timeframe] = frame.loc[complete]

        # The latest date alone is not enough: a cache containing only the
        # morning portion of the previous session must not pass as fresh.
        # Reject non-standard prior sessions and require the final completed
        # native candle for each regular-session intraday interval.
        previous_status = regular_session_status(venue, expected_previous_session)
        if previous_status.get("status") != "REGULAR_SESSION":
            raise RuntimeError(
                f"Previous {venue} session was not a standard 09:15-15:30 session; "
                "refusing potentially incomplete intraday history."
            )
        expected_last = {
            "1h": clock_time(14, 15),
            "15m": clock_time(15, 15),
            "5m": clock_time(15, 25),
        }
        for timeframe, expected_time in expected_last.items():
            expected_stamp = pd.Timestamp(
                datetime.combine(expected_previous_session, expected_time)
            ).tz_localize(IST)
            frame = native_frames[timeframe]
            if frame.empty or frame.index[-1] != expected_stamp:
                actual = frame.index[-1].isoformat() if not frame.empty else "NO_CANDLES"
                raise RuntimeError(
                    f"Incomplete {timeframe} history for {underlying}: expected final "
                    f"completed candle {expected_stamp.isoformat()}, got {actual}."
                )
        # A correct final timestamp alone does not prove that the middle of
        # the session is intact. Index candles are expected at every regular
        # interval; reject gaps and out-of-session rows rather than building
        # market structure from a partially observed session.
        for timeframe, expected_starts in expected_session_starts.items():
            frame = native_frames[timeframe]
            actual_starts = pd.DatetimeIndex(
                frame.index[[stamp.date() == expected_previous_session for stamp in frame.index]]
            )
            if not actual_starts.equals(expected_starts):
                missing = expected_starts.difference(actual_starts)
                unexpected = actual_starts.difference(expected_starts)
                raise RuntimeError(
                    f"Incomplete {timeframe} session history for {underlying}: "
                    f"expected {len(expected_starts)} regular-session candles, "
                    f"got {len(actual_starts)}; missing={len(missing)}, "
                    f"unexpected={len(unexpected)}."
                )

        for timeframe in ("1d", "4h", "1h", "15m", "5m"):
            if len(native_frames[timeframe]) < 20:
                raise RuntimeError(
                    f"Insufficient {timeframe} history for {underlying}: "
                    f"expected at least 20 completed bars, got {len(native_frames[timeframe])}."
                )

        expected_4h = pd.Timestamp(
            datetime.combine(expected_previous_session, clock_time(9, 15))
        ).tz_localize(IST)
        four_hour = native_frames["4h"]
        if four_hour.empty or four_hour.index[-1] != expected_4h:
            actual = four_hour.index[-1].isoformat() if not four_hour.empty else "NO_CANDLES"
            raise RuntimeError(
                f"Incomplete 4h history for {underlying}: expected final completed "
                f"session-aligned candle {expected_4h.isoformat()}, got {actual}."
            )

        # Commit refreshed cache files only after every timeframe passes
        # complete-session validation. A bad partial response must not poison
        # the cache and suppress a clean retry on the next run.
        for cache_path, cache_frame in pending_cache_writes:
            self._write_cache(cache_path, cache_frame)
        return native_frames, sources
