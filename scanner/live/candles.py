"""Build local 5-minute NSE OHLCV candles from Angel One live quote ticks."""
from __future__ import annotations

import threading
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
CANDLE_COLUMNS = [
    "symbol", "token", "timestamp", "open", "high", "low", "close",
    "volume", "tick_count", "last_tick_ist", "volume_quality",
]



def supported_index_spot_tokens(exchange_token_map: dict[int, dict[str, str]]) -> dict[str, str]:
    """Return only NIFTY/BANKNIFTY/SENSEX spot tokens; never VIX or futures."""
    allowed = {"NIFTY", "BANKNIFTY", "SENSEX"}
    result: dict[str, str] = {}
    for instruments in exchange_token_map.values():
        for token, label in instruments.items():
            symbol = str(label).strip().upper()
            if symbol not in allowed:
                continue
            token_text = str(token).strip()
            if not token_text.isdigit():
                raise ValueError(f"Invalid index spot token for {symbol}.")
            if symbol in result.values() or token_text in result:
                raise ValueError(f"Duplicate index spot token mapping for {symbol}.")
            result[token_text] = symbol
    missing = allowed.difference(result.values())
    if missing:
        raise ValueError("Missing supported index spot tokens: " + ", ".join(sorted(missing)))
    return result


class CandleBuilder:
    """Thread-safe 5-minute candle aggregator using exchange timestamps.

    SmartAPI prices are supplied in paise and converted to rupees. Volume is
    derived from the exchange's cumulative day-volume field. The first tick for
    a token uses last-trade quantity and is explicitly marked as a partial
    baseline; later ticks use cumulative-volume differences.
    """

    def __init__(self, token_to_symbol: dict[str, str], interval_minutes: int = 5):
        if not token_to_symbol:
            raise ValueError("token_to_symbol cannot be empty.")
        if interval_minutes != 5:
            raise ValueError("This live radar currently supports 5-minute candles only.")
        self.token_to_symbol = {str(k): str(v) for k, v in token_to_symbol.items()}
        self.interval_minutes = interval_minutes
        self._bars: dict[tuple[str, datetime], dict] = {}
        self._last_day_volume: dict[str, int] = {}
        self._last_tick_time: dict[str, datetime] = {}
        self._session_date = None
        self._tick_count = 0
        self._lock = threading.RLock()

    @staticmethod
    def _bucket_start(stamp: datetime, interval_minutes: int) -> datetime:
        minute = (stamp.minute // interval_minutes) * interval_minutes
        return stamp.replace(minute=minute, second=0, microsecond=0)

    def _reset_session(self, session_date):
        self._bars.clear()
        self._last_day_volume.clear()
        self._last_tick_time.clear()
        self._tick_count = 0
        self._session_date = session_date

    def process_tick(self, tick: dict) -> bool:
        """Accept one SmartAPI Snap Quote dictionary; return False if invalid/stale."""
        try:
            token = str(tick["token"])
            symbol = self.token_to_symbol[token]
            timestamp_ms = int(tick["exchange_timestamp"])
            price_paise = int(tick["last_traded_price"])
            day_volume = max(0, int(tick.get("volume_trade_for_the_day", 0)))
            last_quantity = max(0, int(tick.get("last_traded_quantity", 0)))
        except (KeyError, TypeError, ValueError, OverflowError):
            return False

        if timestamp_ms <= 0 or price_paise <= 0:
            return False

        stamp = datetime.fromtimestamp(timestamp_ms / 1000.0, tz=IST)
        price = price_paise / 100.0
        with self._lock:
            if self._session_date is not None and stamp.date() < self._session_date:
                return False
            if self._session_date != stamp.date():
                self._reset_session(stamp.date())

            previous_stamp = self._last_tick_time.get(token)
            if previous_stamp is not None and stamp <= previous_stamp:
                return False

            previous_volume = self._last_day_volume.get(token)
            if previous_volume is None:
                # A first quote inside the 09:15–09:20 opening bucket carries
                # the cumulative session volume from the cash-market open.
                # Later first observations cannot reconstruct missed volume.
                if time(9, 15) <= stamp.time() < time(9, 20):
                    volume_delta = day_volume
                    volume_quality = "FIRST_BUCKET_CUMULATIVE_FROM_OPEN"
                else:
                    volume_delta = last_quantity
                    volume_quality = "PARTIAL_FIRST_TICK_BASELINE"
            elif day_volume >= previous_volume:
                volume_delta = day_volume - previous_volume
                volume_quality = "CUMULATIVE_VOLUME_DELTA"
            else:
                # Counter regressions are not interpreted as negative volume.
                volume_delta = 0
                volume_quality = "COUNTER_RESET_REBASE"

            bucket = self._bucket_start(stamp, self.interval_minutes)
            key = (symbol, bucket)
            bar = self._bars.get(key)
            if bar is None:
                bar = {
                    "symbol": symbol,
                    "token": token,
                    "timestamp": bucket,
                    "open": price,
                    "high": price,
                    "low": price,
                    "close": price,
                    "volume": volume_delta,
                    "tick_count": 1,
                    "last_tick_ist": stamp,
                    "volume_quality": volume_quality,
                }
                self._bars[key] = bar
            else:
                bar["high"] = max(float(bar["high"]), price)
                bar["low"] = min(float(bar["low"]), price)
                bar["close"] = price
                bar["volume"] = int(bar["volume"]) + volume_delta
                bar["tick_count"] = int(bar["tick_count"]) + 1
                bar["last_tick_ist"] = stamp
                if volume_quality == "COUNTER_RESET_REBASE":
                    bar["volume_quality"] = volume_quality

            self._last_day_volume[token] = day_volume
            self._last_tick_time[token] = stamp
            self._tick_count += 1
            return True

    def to_frame(self, *, completed_before: datetime | None = None) -> pd.DataFrame:
        """Return accumulated bars; optionally exclude candles not yet closed."""
        with self._lock:
            rows = [dict(item) for item in self._bars.values()]
        if completed_before is not None:
            cutoff = completed_before
            if cutoff.tzinfo is None or cutoff.utcoffset() is None:
                raise ValueError("completed_before must be timezone-aware.")
            rows = [
                row for row in rows
                if row["timestamp"] + timedelta(minutes=self.interval_minutes) <= cutoff.astimezone(IST)
            ]
        if not rows:
            return pd.DataFrame(columns=CANDLE_COLUMNS)
        frame = pd.DataFrame(rows, columns=CANDLE_COLUMNS)
        frame = frame.sort_values(["symbol", "timestamp"]).reset_index(drop=True)
        return frame

    def save_csv(self, path: str | Path, *, completed_before: datetime | None = None) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        frame = self.to_frame(completed_before=completed_before)
        temporary = destination.with_suffix(destination.suffix + ".tmp")
        frame.to_csv(temporary, index=False)
        temporary.replace(destination)
        return destination

    def status(
        self,
        *,
        as_of: datetime | None = None,
        stale_after_seconds: int = 120,
    ) -> dict:
        """Return tick freshness, not merely whether any tick was ever seen."""
        current = as_of or datetime.now(IST)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware.")
        if stale_after_seconds <= 0:
            raise ValueError("stale_after_seconds must be positive.")

        with self._lock:
            seen = len(self._last_tick_time)
            latest = max(self._last_tick_time.values()) if self._last_tick_time else None
            tick_count = self._tick_count
            session_date = self._session_date

        age = (current.astimezone(IST) - latest).total_seconds() if latest else None
        if latest is None:
            health = "WAITING_FOR_TICKS"
        elif age < -5:
            health = "TIMESTAMP_INVALID"
        elif age > stale_after_seconds:
            health = "STALE"
        else:
            health = "RECEIVING"

        return {
            "provider": "ANGELONE_SMARTAPI",
            "feed_type": "WEBSOCKET_SNAP_QUOTE",
            "interval_minutes": self.interval_minutes,
            "expected_instruments": len(self.token_to_symbol),
            "instruments_with_ticks": seen,
            "tick_count": tick_count,
            "last_tick_ist": latest.isoformat() if latest else None,
            "last_tick_age_seconds": round(age, 1) if age is not None else None,
            "session_date": session_date.isoformat() if session_date else None,
            "status": health,
        }
