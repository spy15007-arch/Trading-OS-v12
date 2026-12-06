"""Fail-closed daily stock momentum and market-anomaly engine.

Signals are research candidates, not trade instructions. Anomaly labels describe
OHLCV patterns only; they do not infer intent or prove manipulation.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
OHLCV = ("Open", "High", "Low", "Close", "Volume")


@dataclass(frozen=True)
class StockEnginePolicy:
    minimum_history_bars: int = 220
    maximum_history_age_days: int = 5
    minimum_price_inr: float = 10.0
    minimum_average_turnover_inr: float = 20_000_000.0
    volume_spike_multiple: float = 3.0
    liquidity_sweep_volume_multiple: float = 1.5
    liquidity_sweep_min_break_pct: float = 0.25
    liquidity_sweep_upper_wick_ratio: float = 0.45
    momentum_event_pct: float = 5.0
    high_move_pct: float = 10.0
    extreme_move_pct: float = 19.0

    def validate(self) -> None:
        if self.minimum_history_bars < 60 or self.maximum_history_age_days < 0:
            raise ValueError("Stock-engine history thresholds are invalid.")
        numeric = (
            self.minimum_price_inr,
            self.minimum_average_turnover_inr,
            self.volume_spike_multiple,
            self.liquidity_sweep_volume_multiple,
            self.liquidity_sweep_min_break_pct,
            self.liquidity_sweep_upper_wick_ratio,
            self.momentum_event_pct,
            self.high_move_pct,
            self.extreme_move_pct,
        )
        if any(not isfinite(float(value)) or value <= 0 for value in numeric):
            raise ValueError("Stock-engine numeric thresholds must be finite and positive.")
        if not 0 < self.liquidity_sweep_upper_wick_ratio <= 1:
            raise ValueError("Liquidity-sweep upper-wick ratio must be in (0, 1].")
        if not self.momentum_event_pct < self.high_move_pct < self.extreme_move_pct:
            raise ValueError("Move thresholds must be strictly increasing.")


def normalize_ohlcv(frame: Any) -> pd.DataFrame | None:
    """Normalise and validate daily OHLCV; malformed rows are discarded."""
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        return None
    data = frame.copy()
    if isinstance(data.columns, pd.MultiIndex):
        flat = []
        for column in data.columns:
            parts = column if isinstance(column, tuple) else (column,)
            match = next(
                (str(part).strip() for part in parts if str(part).strip().lower() in {x.lower() for x in OHLCV}),
                str(parts[0]),
            )
            flat.append(match)
        data.columns = flat
    rename = {
        column: next((field for field in OHLCV if str(column).strip().lower() == field.lower()), column)
        for column in data.columns
    }
    data = data.rename(columns=rename)
    data = data.loc[:, ~data.columns.duplicated(keep="last")]
    if not all(field in data.columns for field in OHLCV):
        return None
    data = data.loc[:, list(OHLCV)].copy()
    for field in OHLCV:
        data[field] = pd.to_numeric(data[field], errors="coerce")
    data = data.replace([np.inf, -np.inf], np.nan).dropna(subset=list(OHLCV))
    data = data[ data["Volume"] >= 0 ]
    prices_valid = (
        (data["Open"] > 0)
        & (data["High"] > 0)
        & (data["Low"] > 0)
        & (data["Close"] > 0)
        & (data["High"] >= data[["Open", "Close", "Low"]].max(axis=1))
        & (data["Low"] <= data[["Open", "Close", "High"]].min(axis=1))
    )
    data = data[prices_valid]
    data = data.sort_index()
    data = data.loc[~data.index.duplicated(keep="last")]
    return data if not data.empty else None


def _session_date(value: Any) -> date:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is not None:
        stamp = stamp.tz_convert(IST)
    return stamp.date()


def inspect_stock(
    symbol: str,
    frame: Any,
    *,
    as_of: datetime | None = None,
    policy: StockEnginePolicy | None = None,
) -> dict[str, Any]:
    """Return OHLCV quality, momentum events and non-attributive anomaly alerts."""
    selected = policy or StockEnginePolicy()
    selected.validate()
    current = as_of or datetime.now(IST)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("Stock-engine evaluation time must be timezone-aware.")
    current = current.astimezone(IST)
    data = normalize_ohlcv(frame)
    clean_symbol = str(symbol).strip().upper().replace(".NS", "")

    if data is None or len(data) < selected.minimum_history_bars:
        return {
            "symbol": clean_symbol,
            "valid": False,
            "reason": "INSUFFICIENT_OR_INVALID_OHLCV_HISTORY",
            "alerts": [],
            "suppress_candidate": True,
        }

    last_date = _session_date(data.index[-1])
    if last_date > current.date():
        return {
            "symbol": clean_symbol,
            "valid": False,
            "reason": "FUTURE_DATED_MARKET_BAR",
            "alerts": [],
            "suppress_candidate": True,
        }
    age_days = (current.date() - last_date).days
    if age_days > selected.maximum_history_age_days:
        return {
            "symbol": clean_symbol,
            "valid": False,
            "reason": f"STALE_DAILY_HISTORY_{age_days}_CALENDAR_DAYS",
            "alerts": [],
            "suppress_candidate": True,
        }

    row = data.iloc[-1]
    previous = data.iloc[-2]
    previous_close = float(previous["Close"])
    price = float(row["Close"])
    high = float(row["High"])
    low = float(row["Low"])
    opening = float(row["Open"])
    volume = float(row["Volume"])
    if price < selected.minimum_price_inr or previous_close <= 0:
        return {
            "symbol": clean_symbol,
            "valid": False,
            "reason": "PRICE_BELOW_MINIMUM_OR_INVALID_PREVIOUS_CLOSE",
            "alerts": [],
            "suppress_candidate": True,
        }

    daily_change_pct = (price / previous_close - 1.0) * 100.0
    gap_pct = (opening / previous_close - 1.0) * 100.0
    prior_20 = data.iloc[-21:-1]
    if len(prior_20) < 20:
        return {
            "symbol": clean_symbol,
            "valid": False,
            "reason": "INSUFFICIENT_PRIOR_20_SESSION_HISTORY",
            "alerts": [],
            "suppress_candidate": True,
        }

    median_volume = float(prior_20["Volume"].median())
    volume_ratio = volume / median_volume if median_volume > 0 else 0.0
    average_turnover = float((prior_20["Close"] * prior_20["Volume"]).mean())
    resistance = float(prior_20["High"].max())
    candle_range = max(high - low, 0.0)
    upper_wick_ratio = (
        max(0.0, high - max(opening, price)) / candle_range
        if candle_range > 0 else 0.0
    )
    close_strength = (price - low) / candle_range if candle_range > 0 else 0.0
    high_break_pct = (high / resistance - 1.0) * 100.0 if resistance > 0 else 0.0
    provisional = last_date == current.date() and current.time() < datetime.strptime("15:30", "%H:%M").time()
    liquidity_flag = average_turnover < selected.minimum_average_turnover_inr

    alerts: list[dict[str, Any]] = []

    def add_alert(code: str, severity: str, headline: str, note: str) -> None:
        alerts.append({
            "symbol": clean_symbol,
            "code": code,
            "severity": severity,
            "headline": headline,
            "note": note,
            "daily_change_pct": round(daily_change_pct, 2),
            "gap_pct": round(gap_pct, 2),
            "volume_ratio": round(volume_ratio, 2),
            "average_turnover_inr": round(average_turnover, 0),
            "resistance": round(resistance, 2),
            "data_date": last_date.isoformat(),
            "data_status": "PROVISIONAL_CURRENT_SESSION_BAR" if provisional else "LAST_AVAILABLE_DAILY_BAR",
        })

    absolute_move = abs(daily_change_pct)
    if daily_change_pct >= selected.extreme_move_pct:
        add_alert("EXTREME_UP_MOVE", "CRITICAL", "19%+ upside move — DO NOT CHASE",
                  "Exceptional one-session move. Wait for a new base and verify executable prices and liquidity.")
    elif daily_change_pct >= selected.high_move_pct:
        add_alert("HIGH_UP_MOVE", "HIGH", "10%+ upside move — WAIT FOR BASE",
                  "Strong one-session expansion; the scanner does not treat this as a fresh entry.")
    elif daily_change_pct >= selected.momentum_event_pct:
        add_alert("MOMENTUM_UP_5_TO_10", "MEDIUM", "5–10% upside momentum event",
                  "Momentum event only. Check live price, traded value and next-session follow-through before acting.")
    elif daily_change_pct <= -selected.extreme_move_pct:
        add_alert("EXTREME_DOWN_MOVE", "CRITICAL", "19%+ downside move",
                  "Exceptional one-session downside expansion. No long entry; investigate event risk.")
    elif daily_change_pct <= -selected.high_move_pct:
        add_alert("HIGH_DOWN_MOVE", "HIGH", "10%+ downside move",
                  "Large downside expansion. Wait for volatility and price structure to stabilise.")
    elif daily_change_pct <= -selected.momentum_event_pct:
        add_alert("MOMENTUM_DOWN_5_TO_10", "MEDIUM", "5–10% downside momentum event",
                  "Downside shock watch. Recheck news, liquidity and price discovery.")

    if abs(gap_pct) >= selected.momentum_event_pct:
        add_alert("GAP_SHOCK", "HIGH", "Large opening gap",
                  "Gap of at least 5% versus prior close; verify the cause and live tradability.")

    if volume_ratio >= selected.volume_spike_multiple:
        add_alert("UNUSUAL_VOLUME", "HIGH", "Unusual volume expansion",
                  "Latest reported volume is at least 3× the prior 20-session median. Provisional daily volume may be incomplete.")

    possible_sweep = (
        high_break_pct >= selected.liquidity_sweep_min_break_pct
        and price < resistance
        and upper_wick_ratio >= selected.liquidity_sweep_upper_wick_ratio
        and volume_ratio >= selected.liquidity_sweep_volume_multiple
    )
    if possible_sweep:
        add_alert(
            "POSSIBLE_LIQUIDITY_SWEEP",
            "HIGH",
            "Possible liquidity-sweep / failed-breakout pattern",
            "Price traded above prior 20-session resistance but closed back below it with an upper wick and elevated volume. This is an OHLCV pattern only, not evidence of manipulation.",
        )

    if close_strength <= 0.25 and volume_ratio >= 2.0 and daily_change_pct > 0:
        add_alert(
            "WEAK_CLOSE_HIGH_VOLUME",
            "HIGH",
            "Weak close after elevated turnover",
            "The session closed in the lower quarter of its range with elevated reported volume; watch for failed follow-through.",
        )

    if liquidity_flag:
        add_alert(
            "LOW_AVERAGE_TURNOVER",
            "WARNING",
            "Average traded value below liquidity threshold",
            f"Prior 20-session average traded value is below ₹{selected.minimum_average_turnover_inr:,.0f}; do not treat this as execution-ready.",
        )

    suppress_candidate = (
        abs(daily_change_pct) >= selected.high_move_pct
        or possible_sweep
        or liquidity_flag
    )
    return {
        "symbol": clean_symbol,
        "valid": True,
        "reason": "OK",
        "last_date": last_date.isoformat(),
        "provisional": provisional,
        "daily_change_pct": round(daily_change_pct, 2),
        "gap_pct": round(gap_pct, 2),
        "volume_ratio": round(volume_ratio, 2),
        "average_turnover_inr": round(average_turnover, 0),
        "resistance": round(resistance, 2),
        "upper_wick_ratio": round(upper_wick_ratio, 2),
        "close_strength": round(close_strength, 2),
        "suppress_candidate": bool(suppress_candidate),
        "alerts": alerts,
    }


def inspect_universe(
    histories: dict[str, Any],
    *,
    as_of: datetime | None = None,
    policy: StockEnginePolicy | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Inspect a symbol->OHLCV map; returns per-symbol diagnostics and alerts."""
    diagnostics: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    for symbol, frame in histories.items():
        result = inspect_stock(symbol, frame, as_of=as_of, policy=policy)
        diagnostics.append({
            "symbol": result["symbol"],
            "valid": result["valid"],
            "reason": result["reason"],
            "suppress_candidate": result.get("suppress_candidate", True),
            "daily_change_pct": result.get("daily_change_pct"),
            "volume_ratio": result.get("volume_ratio"),
            "data_date": result.get("last_date"),
        })
        alerts.extend(result.get("alerts", []))
    alerts.sort(
        key=lambda item: (
            {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "WARNING": 3}.get(item["severity"], 9),
            -abs(float(item.get("daily_change_pct") or 0)),
            item["symbol"],
        )
    )
    return diagnostics, alerts
