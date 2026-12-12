"""Deterministic daily market-structure map calculations.

The service is deliberately data-source agnostic. Callers supply validated OHLCV
frames for completed candles. The returned daily map is a snapshot intended to
be calculated before 09:15 Asia/Kolkata and held constant for that session.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, time
from pathlib import Path
from typing import Mapping

from .elliott import analyse_elliott_candidates
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
TIMEFRAME_WEIGHTS = {"1d": 6, "4h": 5, "1h": 4, "15m": 2, "5m": 1}
REQUIRED_COLUMNS = ("High", "Low", "Close")


def _normalise_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(columns=list(REQUIRED_COLUMNS))
    data = frame.copy()
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = [str(col[0]) for col in data.columns]
    lookup = {str(col).strip().lower(): col for col in data.columns}
    rename = {}
    for name in ("open", "high", "low", "close", "volume"):
        if name in lookup:
            rename[lookup[name]] = name.title()
    data = data.rename(columns=rename)
    missing = [name for name in REQUIRED_COLUMNS if name not in data.columns]
    if missing:
        raise ValueError("OHLC frame missing required columns: " + ", ".join(missing))
    if not isinstance(data.index, pd.DatetimeIndex):
        if "Datetime" in data.columns:
            data = data.set_index(pd.to_datetime(data.pop("Datetime"), errors="coerce"))
        elif "Date" in data.columns:
            data = data.set_index(pd.to_datetime(data.pop("Date"), errors="coerce"))
        else:
            raise ValueError("OHLC frame must have a DatetimeIndex or Date/Datetime column")
    data = data[~data.index.isna()]
    # Duplicate source timestamps are a data-integrity failure even when one
    # duplicate later fails OHLC validation; detect them before row filtering.
    if data.index.has_duplicates:
        raise ValueError("Duplicate market-structure candle timestamps detected.")
    for name in ("Open", "High", "Low", "Close", "Volume"):
        if name in data.columns:
            data[name] = pd.to_numeric(data[name], errors="coerce")
    data = data.dropna(subset=list(REQUIRED_COLUMNS))
    data = data[(data["High"] >= data["Low"]) & (data["High"] > 0) & (data["Low"] > 0)]
    return data.sort_index()


def _date_for_index(value) -> date:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is not None:
        stamp = stamp.tz_convert(IST)
    return stamp.date()


def _timestamp_order_key(value) -> int:
    """Comparable nanosecond key; naive exchange timestamps are interpreted as IST."""
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize(IST)
    else:
        stamp = stamp.tz_convert(IST)
    return stamp.value


def calculate_cpr(high: float, low: float, close: float) -> dict:
    """Calculate classic daily CPR from the previous completed session."""
    high, low, close = float(high), float(low), float(close)
    if not all(pd.notna(value) for value in (high, low, close)) or high < low or low <= 0:
        raise ValueError("Invalid previous-session OHLC values for CPR")
    pivot = (high + low + close) / 3.0
    bc = (high + low) / 2.0
    tc = (2.0 * pivot) - bc
    return {"pivot": round(pivot, 4), "tc": round(max(tc, bc), 4), "bc": round(min(tc, bc), 4)}


def _swing_points(frame: pd.DataFrame, timeframe: str, window: int = 2) -> list[dict]:
    if len(frame) < (window * 2 + 1):
        return []
    highs = frame["High"].astype(float).tolist()
    lows = frame["Low"].astype(float).tolist()
    dates = list(frame.index)
    points = []
    for i in range(window, len(frame) - window):
        left_h, right_h = highs[i-window:i], highs[i+1:i+window+1]
        left_l, right_l = lows[i-window:i], lows[i+1:i+window+1]
        if highs[i] > max(left_h) and highs[i] >= max(right_h):
            points.append({"kind": "RESISTANCE", "price": highs[i], "time": dates[i], "confirmation_time": dates[i + window], "timeframe": timeframe})
        if lows[i] < min(left_l) and lows[i] <= min(right_l):
            points.append({"kind": "SUPPORT", "price": lows[i], "time": dates[i], "confirmation_time": dates[i + window], "timeframe": timeframe})
    return points


def _cluster_zones(points: list[dict], tolerance_pct: float) -> list[dict]:
    zones = []
    for kind in ("SUPPORT", "RESISTANCE"):
        candidates = sorted((p for p in points if p["kind"] == kind), key=lambda p: p["price"])
        clusters: list[list[dict]] = []
        for point in candidates:
            if not clusters:
                clusters.append([point])
                continue
            centre = sum(x["price"] for x in clusters[-1]) / len(clusters[-1])
            if abs(point["price"] - centre) / centre <= tolerance_pct:
                clusters[-1].append(point)
            else:
                clusters.append([point])
        for cluster in clusters:
            prices = [float(p["price"]) for p in cluster]
            frames = sorted({p["timeframe"] for p in cluster}, key=lambda x: TIMEFRAME_WEIGHTS.get(x, 0), reverse=True)
            weight = sum(TIMEFRAME_WEIGHTS.get(x, 0) for x in frames)
            touches = len(cluster)
            # Reward independent timeframe agreement, but do not let many swings
            # from one low timeframe masquerade as broad market confluence.
            diversity_bonus = max(0, len(frames) - 1) * 8
            score = min(100, 20 + weight * 4 + min(touches, 5) * 4 + diversity_bonus)
            has_major_timeframe = bool({"1d", "4h", "1h"}.intersection(frames))
            strong = len(frames) >= 3 and has_major_timeframe and touches >= 3 and score >= 70
            moderate = len(frames) >= 2 and has_major_timeframe and touches >= 2 and score >= 48
            zones.append({
                "kind": kind,
                "low": round(min(prices), 4),
                "high": round(max(prices), 4),
                "mid": round(sum(prices) / len(prices), 4),
                "timeframes": frames,
                "touches": touches,
                "evidence_score": score,
                "evidence_label": "strong confluence" if strong else "moderate confluence" if moderate else "limited evidence",
                "confidence_basis": {
                    "timeframe_count": len(frames),
                    "includes_major_timeframe": has_major_timeframe,
                    "independent_swing_touches": touches,
                    "heuristic_not_probability": True,
                },
                "status": "ACTIVE",
                "first_touch_time": (
                    pd.Timestamp(min((p["time"] for p in cluster if p.get("time") is not None),
                                     key=_timestamp_order_key)).isoformat()
                    if any(p.get("time") is not None for p in cluster) else None
                ),
                "last_touch_time": (
                    pd.Timestamp(max((p["time"] for p in cluster if p.get("time") is not None),
                                     key=_timestamp_order_key)).isoformat()
                    if any(p.get("time") is not None for p in cluster) else None
                ),
            })
    return sorted(zones, key=lambda z: z["mid"])


def _consolidation_ranges(
    frames: Mapping[str, pd.DataFrame],
    *,
    window: int = 10,
    stride: int = 5,
    max_range_pct: float = 0.0125,
) -> list[dict]:
    """Find conservative, heuristic range candidates from completed OHLC bars.

    These are descriptive chart zones only; they are not breakout signals.
    Overlapping qualifying windows are merged when their combined range remains
    within the configured compression threshold.
    """
    if window < 3 or stride < 1 or not 0 < max_range_pct <= 0.05:
        raise ValueError("Invalid consolidation detector parameters")
    output: list[dict] = []
    for timeframe in TIMEFRAME_WEIGHTS:
        frame = frames.get(timeframe)
        if frame is None or len(frame) < window:
            continue
        candidates: list[dict] = []
        for start in range(0, len(frame) - window + 1, stride):
            sample = frame.iloc[start:start + window]
            high = float(sample["High"].max())
            low = float(sample["Low"].min())
            centre = float(sample["Close"].median())
            if centre <= 0:
                continue
            width_pct = (high - low) / centre
            if width_pct > max_range_pct:
                continue
            candidate = {
                "timeframe": timeframe,
                "start_time": pd.Timestamp(sample.index[0]).isoformat(),
                "end_time": pd.Timestamp(sample.index[-1]).isoformat(),
                "low": round(low, 4),
                "high": round(high, 4),
                "width_pct": round(width_pct, 6),
                "bars": window,
                "status": "CONSOLIDATION_CANDIDATE",
                "basis": "rolling range-compression heuristic; not a breakout signal",
            }
            if candidates and pd.Timestamp(candidate["start_time"]) <= pd.Timestamp(candidates[-1]["end_time"]):
                previous = candidates[-1]
                merged_start = pd.Timestamp(previous["start_time"])
                merged_end = pd.Timestamp(candidate["end_time"])
                merged_sample = frame.loc[
                    (frame.index >= merged_start) & (frame.index <= merged_end)
                ]
                merged_low = float(merged_sample["Low"].min())
                merged_high = float(merged_sample["High"].max())
                merged_centre = float(merged_sample["Close"].median())
                merged_width = (
                    (merged_high - merged_low) / merged_centre
                    if merged_centre > 0 else float("inf")
                )
                if merged_width <= max_range_pct:
                    previous["end_time"] = candidate["end_time"]
                    previous["low"] = round(merged_low, 4)
                    previous["high"] = round(merged_high, 4)
                    previous["width_pct"] = round(merged_width, 6)
                    previous["bars"] = int(len(merged_sample))
                    continue
            candidates.append(candidate)
        output.extend(candidates)
    return output



def _zone_role_reversals(
    frames: Mapping[str, pd.DataFrame],
    zones: list[dict],
    *,
    retest_bars: int = 5,
    tolerance_pct: float = 0.002,
) -> list[dict]:
    """Identify completed-bar break/retest evidence for support/resistance role changes.

    A close beyond a zone is only a breakout candidate. It is marked confirmed
    only when a later completed bar retests the boundary and closes back on the
    breakout side. No intrabar or future data is used.
    """
    if retest_bars < 1 or not 0 < tolerance_pct <= 0.02:
        raise ValueError("Invalid role-reversal detector parameters")
    events: list[dict] = []
    for zone_index, zone in enumerate(zones):
        try:
            if zone.get("last_touch_time") is None:
                continue
            if zone.get("kind") not in {"SUPPORT", "RESISTANCE"}:
                continue
            boundary = float(zone["high"] if zone["kind"] == "RESISTANCE" else zone["low"])
            start_after = pd.Timestamp(zone["last_touch_time"])
        except (KeyError, TypeError, ValueError):
            continue
        for timeframe in TIMEFRAME_WEIGHTS:
            raw = frames.get(timeframe)
            if raw is None or raw.empty:
                continue
            frame = _normalise_frame(raw)
            if frame.empty:
                continue
            order_keys = [_timestamp_order_key(value) for value in frame.index]
            start_key = _timestamp_order_key(start_after)
            first_after = next((position for position, key in enumerate(order_keys) if key > start_key), None)
            if first_after is None:
                continue
            # Retain the last pre-break candle so a breakout on the very first
            # bar after the zone touch can still be compared with its prior close.
            frame = frame.iloc[max(0, first_after - 1):]
            if len(frame) < 2:
                continue
            closes = frame["Close"].astype(float).tolist()
            highs = frame["High"].astype(float).tolist()
            lows = frame["Low"].astype(float).tolist()
            stamps = list(frame.index)
            for i in range(1, len(frame)):
                if _timestamp_order_key(stamps[i]) <= start_key:
                    continue
                if zone["kind"] == "RESISTANCE":
                    crossed = closes[i - 1] <= boundary and closes[i] > boundary
                    direction, new_role = "UPSIDE_BREAK", "SUPPORT"
                    retested = lambda j: lows[j] <= boundary * (1 + tolerance_pct) and closes[j] > boundary
                else:
                    crossed = closes[i - 1] >= boundary and closes[i] < boundary
                    direction, new_role = "DOWNSIDE_BREAK", "RESISTANCE"
                    retested = lambda j: highs[j] >= boundary * (1 - tolerance_pct) and closes[j] < boundary
                if not crossed:
                    continue
                end = min(len(frame), i + 1 + retest_bars)
                retest_index = next((j for j in range(i + 1, end) if retested(j)), None)
                events.append({
                    "zone_index": zone_index,
                    "original_role": zone["kind"],
                    "new_role": new_role,
                    "direction": direction,
                    "timeframe": timeframe,
                    "boundary": round(boundary, 4),
                    "break_time": pd.Timestamp(stamps[i]).isoformat(),
                    "retest_time": pd.Timestamp(stamps[retest_index]).isoformat() if retest_index is not None else None,
                    "status": "CONFIRMED_ROLE_REVERSAL" if retest_index is not None else "BREAKOUT_AWAITING_RETEST",
                    "basis": "completed candle close beyond zone; confirmation requires later completed-bar retest and close holding beyond boundary",
                })
                # Keep only the first breakout event per zone/timeframe; subsequent
                # recrosses are separate market episodes and require a new map.
                break
    return events


def _zone_reaction_markers(
    frames: Mapping[str, pd.DataFrame],
    zones: list[dict],
) -> list[dict]:
    """Find the latest completed-candle rejection from each zone/timeframe.

    A reaction is only a descriptive candidate: price must trade into the zone
    and close back outside it. It is not an entry signal or a guarantee that the
    zone will hold.
    """
    events: list[dict] = []
    for zone_index, zone in enumerate(zones):
        try:
            if zone.get("kind") not in {"SUPPORT", "RESISTANCE"}:
                continue
            if zone.get("last_touch_time") is None:
                continue
            zone_low, zone_high = float(zone["low"]), float(zone["high"])
            if zone_low <= 0 or zone_high < zone_low:
                continue
            last_touch_key = _timestamp_order_key(zone["last_touch_time"])
        except (KeyError, TypeError, ValueError):
            continue
        for timeframe in TIMEFRAME_WEIGHTS:
            raw = frames.get(timeframe)
            if raw is None or raw.empty:
                continue
            frame = _normalise_frame(raw)
            latest = None
            for stamp, candle in frame.iterrows():
                if _timestamp_order_key(stamp) <= last_touch_key:
                    continue
                high, low, close = float(candle["High"]), float(candle["Low"]), float(candle["Close"])
                traded_into_zone = low <= zone_high and high >= zone_low
                if not traded_into_zone:
                    continue
                if zone["kind"] == "SUPPORT" and close > zone_high:
                    direction, marker_price = "BULLISH_REJECTION", low
                elif zone["kind"] == "RESISTANCE" and close < zone_low:
                    direction, marker_price = "BEARISH_REJECTION", high
                else:
                    continue
                latest = {
                    "zone_index": zone_index,
                    "zone_kind": zone["kind"],
                    "timeframe": timeframe,
                    "time": pd.Timestamp(stamp).isoformat(),
                    "price": round(marker_price, 4),
                    "close": round(close, 4),
                    "zone_low": round(zone_low, 4),
                    "zone_high": round(zone_high, 4),
                    "direction": direction,
                    "status": "REACTION_CANDIDATE",
                    "basis": "completed candle traded into zone and closed back outside; descriptive evidence only, not an entry signal",
                }
            if latest is not None:
                events.append(latest)
    return events


def _annotate_zone_states(
    zones: list[dict],
    role_reversals: list[dict],
    reaction_markers: list[dict],
) -> None:
    """Attach the strongest timeframe's confirmed/pending role state to each zone."""
    for zone_index, zone in enumerate(zones):
        events = [item for item in role_reversals if item.get("zone_index") == zone_index]
        events.sort(
            key=lambda item: TIMEFRAME_WEIGHTS.get(item.get("timeframe", ""), 0),
            reverse=True,
        )
        reactions = [item for item in reaction_markers if item.get("zone_index") == zone_index]
        zone["reaction_count"] = len(reactions)
        zone["last_reaction_time"] = max(
            (item.get("time") for item in reactions if item.get("time")),
            default=None,
        )
        if not events:
            zone["role_reversal_status"] = "NONE"
            zone["current_role"] = zone["kind"]
            continue
        selected = events[0]
        confirmed = selected.get("status") == "CONFIRMED_ROLE_REVERSAL"
        zone["role_reversal_status"] = selected.get("status")
        zone["role_reversal_timeframe"] = selected.get("timeframe")
        zone["role_reversal_time"] = selected.get("retest_time") or selected.get("break_time")
        zone["current_role"] = selected.get("new_role") if confirmed else zone["kind"]
        zone["status"] = "ROLE_REVERSED" if confirmed else "BREAKOUT_AWAITING_RETEST"
        zone["role_reversal_basis"] = selected.get("basis", "")


def _trendlines(points: list[dict], frames: Mapping[str, pd.DataFrame] | None = None) -> list[dict]:
    lines = []
    for timeframe in ("1d", "4h", "1h", "15m", "5m"):
        for kind in ("SUPPORT", "RESISTANCE"):
            selected = sorted(
                (p for p in points if p["timeframe"] == timeframe and p["kind"] == kind),
                key=lambda p: _timestamp_order_key(p["time"]),
            )
            if len(selected) < 2:
                continue

            # A confirmed line must have at least three independent swing
            # touches between its displayed anchors. Do not count old points
            # on an extrapolated line before anchor_1.
            confirmed_pairs = []
            for left_index in range(len(selected) - 2):
                for right_index in range(left_index + 2, len(selected)):
                    first, last = selected[left_index], selected[right_index]
                    x1 = _timestamp_order_key(first["time"])
                    x2 = _timestamp_order_key(last["time"])
                    if x2 <= x1:
                        continue
                    slope = (float(last["price"]) - float(first["price"])) / (x2 - x1)
                    tolerance = max(abs(float(first["price"])), abs(float(last["price"]))) * 0.003
                    touches = 0
                    residual = 0.0
                    for point in selected[left_index:right_index + 1]:
                        x = _timestamp_order_key(point["time"])
                        projected = float(first["price"]) + slope * (x - x1)
                        error = abs(float(point["price"]) - projected)
                        if error <= tolerance:
                            touches += 1
                            residual += error
                    if touches >= 3:
                        confirmed_pairs.append((x2, touches, -residual, first, last, slope, tolerance))

            if confirmed_pairs:
                _, touches, _, first, last, slope, tolerance = max(
                    confirmed_pairs, key=lambda item: (item[0], item[1], item[2])
                )
                x1 = _timestamp_order_key(first["time"])
                x2 = _timestamp_order_key(last["time"])
            else:
                first, last = selected[-2], selected[-1]
                x1, x2 = _timestamp_order_key(first["time"]), _timestamp_order_key(last["time"])
                if x2 <= x1:
                    continue
                slope = (float(last["price"]) - float(first["price"])) / (x2 - x1)
                tolerance = max(abs(float(first["price"])), abs(float(last["price"]))) * 0.003
                touches = 0
                for point in (first, last):
                    x = _timestamp_order_key(point["time"])
                    projected = float(first["price"]) + slope * (x - x1)
                    if abs(float(point["price"]) - projected) <= tolerance:
                        touches += 1

            violations = []
            frame = _normalise_frame(frames[timeframe]) if frames and timeframe in frames else None
            if frame is not None and not frame.empty:
                for stamp, candle in frame.iterrows():
                    x = _timestamp_order_key(stamp)
                    if x < x1:
                        continue
                    projected = float(first["price"]) + slope * (x - x1)
                    close = float(candle["Close"])
                    broken = close < projected - tolerance if kind == "SUPPORT" else close > projected + tolerance
                    if broken:
                        violations.append(pd.Timestamp(stamp).isoformat())
            status = (
                "INVALIDATED" if violations
                else "CONFIRMED_THREE_TOUCH" if touches >= 3
                else "CANDIDATE_TWO_ANCHOR"
            )
            lines.append({
                "timeframe": timeframe,
                "kind": "ASCENDING" if slope > 0 else "DESCENDING" if slope < 0 else "FLAT",
                "role": kind,
                "anchor_1": {"time": pd.Timestamp(first["time"]).isoformat(), "price": round(float(first["price"]), 4)},
                "anchor_2": {"time": pd.Timestamp(last["time"]).isoformat(), "price": round(float(last["price"]), 4)},
                "slope_per_day": round(slope * 86_400_000_000_000, 6),
                "confirmed_swings": touches,
                "status": status,
                "violation_count": len(violations),
                "first_violation_time": violations[0] if violations else None,
                "validation_basis": "three swing touches must lie between displayed anchors; completed candle closes must not break the projected support/resistance line",
                "touch_tolerance_pct": 0.3,
            })
    return lines


def _fibonacci_levels(points: list[dict]) -> list[dict]:
    """Return retracement levels only for a completed, ordered swing high/low pair."""
    output = []
    for timeframe in ("1d", "4h", "1h"):
        selected = sorted(
            (p for p in points if p["timeframe"] == timeframe),
            key=lambda p: _timestamp_order_key(p["time"]),
        )
        if len(selected) < 2:
            continue
        # Find the most recent adjacent opposite-kind swing pair.
        pair = None
        for left, right in zip(selected[:-1], selected[1:]):
            if left["kind"] != right["kind"]:
                pair = (left, right)
        if pair is None:
            continue
        first, second = pair
        low_point, high_point = (first, second) if first["kind"] == "SUPPORT" else (second, first)
        low, high = float(low_point["price"]), float(high_point["price"])
        if high <= low:
            continue
        direction = "UP" if second["kind"] == "RESISTANCE" else "DOWN"
        ratios = (0.236, 0.382, 0.5, 0.618, 0.786)
        levels = []
        for ratio in ratios:
            price = high - (high - low) * ratio if direction == "UP" else low + (high - low) * ratio
            levels.append({"ratio": ratio, "price": round(price, 4)})
        extension_levels = []
        for ratio in (1.272, 1.618, 2.0):
            price = low + (high - low) * ratio if direction == "UP" else high - (high - low) * ratio
            extension_levels.append({"ratio": ratio, "price": round(price, 4)})
        output.append({
            "timeframe": timeframe,
            "direction": direction,
            "swing_low": {"time": pd.Timestamp(low_point["time"]).isoformat(), "price": round(low, 4)},
            "swing_high": {"time": pd.Timestamp(high_point["time"]).isoformat(), "price": round(high, 4)},
            "retracements": levels,
            "extensions": extension_levels,
            "status": "VALID_SWING_ANCHORS",
        })
    return output


def _channels(trendlines: list[dict]) -> list[dict]:
    """Pair same-timeframe rising/falling support and resistance lines as channel candidates."""
    channels = []
    for timeframe in ("1d", "4h", "1h", "15m", "5m"):
        support = [x for x in trendlines if x["timeframe"] == timeframe and x["role"] == "SUPPORT"]
        resistance = [x for x in trendlines if x["timeframe"] == timeframe and x["role"] == "RESISTANCE"]
        for lower in support:
            for upper in resistance:
                lower_slope = lower["slope_per_day"]
                upper_slope = upper["slope_per_day"]
                # Parallelism is judged relative to the larger slope magnitude.
                scale = max(abs(lower_slope), abs(upper_slope), 1e-9)
                if abs(lower_slope - upper_slope) / scale > 0.35:
                    continue
                if lower["kind"] != upper["kind"]:
                    continue
                if lower.get("status") != "CONFIRMED_THREE_TOUCH" or upper.get("status") != "CONFIRMED_THREE_TOUCH":
                    continue
                # Compare both lines over their common time interval rather
                # than comparing anchors that may have different timestamps.
                lower_start = pd.Timestamp(lower["anchor_1"]["time"]).value
                lower_end = pd.Timestamp(lower["anchor_2"]["time"]).value
                upper_start = pd.Timestamp(upper["anchor_1"]["time"]).value
                upper_end = pd.Timestamp(upper["anchor_2"]["time"]).value
                common_start = max(lower_start, upper_start)
                common_end = min(lower_end, upper_end)
                if common_start >= common_end:
                    continue
                def project(line: dict, timestamp_ns: int) -> float:
                    anchor = line["anchor_1"]
                    anchor_ns = pd.Timestamp(anchor["time"]).value
                    slope_per_ns = float(line["slope_per_day"]) / 86_400_000_000_000
                    return float(anchor["price"]) + slope_per_ns * (timestamp_ns - anchor_ns)
                start_gap = project(upper, common_start) - project(lower, common_start)
                end_gap = project(upper, common_end) - project(lower, common_end)
                if start_gap <= 0 or end_gap <= 0:
                    continue
                # Parallel boundaries should preserve channel width across their
                # shared interval. A loose slope-only percentage can accept visibly
                # converging/diverging lines, especially when both slopes are small.
                mean_gap = (start_gap + end_gap) / 2.0
                width_drift = abs(end_gap - start_gap) / mean_gap
                if width_drift > 0.10:
                    continue
                channels.append({
                    "timeframe": timeframe,
                    "direction": lower["kind"],
                    "lower_boundary": lower,
                    "upper_boundary": upper,
                    "status": "CONFIRMED_PARALLEL_CHANNEL",
                })
    return channels


def _historical_extremes(daily: pd.DataFrame) -> dict:
    """Report observed-window extremes without mislabelling a limited lookback as ATH/ATL."""
    if daily is None or daily.empty:
        return {
            "ath": None, "atl": None, "status": "INSUFFICIENT_HISTORY",
            "observed_high": None, "observed_low": None,
            "history_start": None, "history_end": None,
            "note": "No reliable daily history is available; ATH/ATL are withheld.",
        }
    return {
        "ath": None,
        "atl": None,
        "status": "INSUFFICIENT_HISTORY",
        "observed_high": round(float(daily["High"].max()), 4),
        "observed_low": round(float(daily["Low"].min()), 4),
        "history_start": _date_for_index(daily.index[0]).isoformat(),
        "history_end": _date_for_index(daily.index[-1]).isoformat(),
        "note": "Observed high/low cover only the available historical window, not verified listing-to-date history; ATH/ATL are withheld.",
    }


def build_daily_market_map(
    frames: Mapping[str, pd.DataFrame],
    session_date: date | str,
    generated_at: datetime,
    tolerance_pct: float = 0.0015,
) -> dict:
    """Build a fixed daily structure map using only candles completed before 09:15 IST."""
    day = date.fromisoformat(session_date) if isinstance(session_date, str) else session_date
    if generated_at.tzinfo is None:
        raise ValueError("generated_at must be timezone-aware")
    generated_ist = generated_at.astimezone(IST)
    if generated_ist.date() != day or generated_ist.time() >= time(9, 15):
        raise ValueError("Daily market map must be generated on session date before 09:15 IST")
    if not 0 < tolerance_pct <= 0.02:
        raise ValueError("tolerance_pct must be between 0 and 0.02")

    cleaned = {}
    for timeframe, raw in frames.items():
        key = str(timeframe).lower()
        if key not in TIMEFRAME_WEIGHTS:
            continue
        frame = _normalise_frame(raw)
        # Exclude all bars stamped on the current session date; the map is pre-open.
        frame = frame[[ _date_for_index(idx) < day for idx in frame.index ]]
        if not frame.empty:
            cleaned[key] = frame

    daily = cleaned.get("1d")
    if daily is None or len(daily) < 2:
        raise ValueError("At least two completed daily candles are required")

    daily_dates = [_date_for_index(idx) for idx in daily.index]
    prior_positions = [i for i, value in enumerate(daily_dates) if value < day]
    if len(prior_positions) < 2:
        raise ValueError("Insufficient completed daily history before session date")
    prev = daily.iloc[prior_positions[-1]]
    prev_day = daily_dates[prior_positions[-1]]
    session_week = day.isocalendar()[:2]
    earlier_weeks = sorted({value.isocalendar()[:2] for value in daily_dates if value < day and value.isocalendar()[:2] < session_week})
    if not earlier_weeks:
        raise ValueError("Insufficient prior-week daily history for PWH/PWL")
    previous_week_id = earlier_weeks[-1]
    prior_week_rows = [i for i, value in enumerate(daily_dates) if value.isocalendar()[:2] == previous_week_id]
    week = daily.iloc[prior_week_rows]
    points = []
    for timeframe, frame in cleaned.items():
        points.extend(_swing_points(frame, timeframe))
    zones = _cluster_zones(points, tolerance_pct)
    role_reversals = _zone_role_reversals(cleaned, zones)
    reaction_markers = _zone_reaction_markers(cleaned, zones)
    _annotate_zone_states(zones, role_reversals, reaction_markers)
    trendlines = _trendlines(points, cleaned)
    pivots = []
    for point in points:
        pivots.append({**point, "time": pd.Timestamp(point["time"]).isoformat(), "confirmation_time": pd.Timestamp(point["confirmation_time"]).isoformat(), "price": round(float(point["price"]), 4)})
    prev_week_high = float(week["High"].max())
    prev_week_low = float(week["Low"].min())
    latest_close = float(prev["Close"])
    return {
        "schema_version": 1,
        "session_date": day.isoformat(),
        "generated_at_ist": generated_ist.isoformat(),
        "locked_for_session": True,
        "data_cutoff": "before 09:15 Asia/Kolkata",
        "previous_session": {
            "date": prev_day.isoformat(),
            "high": round(float(prev["High"]), 4),
            "low": round(float(prev["Low"]), 4),
            "close": round(latest_close, 4),
            "pdh": round(float(prev["High"]), 4),
            "pdl": round(float(prev["Low"]), 4),
        },
        "previous_week": {"pwh": round(prev_week_high, 4), "pwl": round(prev_week_low, 4)},
        "historical_extremes": _historical_extremes(daily),
        "cpr": calculate_cpr(float(prev["High"]), float(prev["Low"]), latest_close),
        "zones": zones,
        "role_reversals": role_reversals,
        "reaction_markers": reaction_markers,
        "consolidation_ranges": _consolidation_ranges(cleaned),
        "trendlines": trendlines,
        "channels": _channels(trendlines),
        "fibonacci": _fibonacci_levels(points),
        "swing_points": pivots,
        "elliott_wave": analyse_elliott_candidates(pivots),
        "timeframes_used": sorted(cleaned, key=lambda x: TIMEFRAME_WEIGHTS[x], reverse=True),
        "warnings": [] if set(TIMEFRAME_WEIGHTS).issubset(cleaned) else [
            "One or more requested timeframes are missing; confidence is limited and the map is not a complete multi-timeframe analysis."
        ],
        "disclaimer": "Evidence scores are heuristic confluence scores, not probabilities or guarantees.",
    }


def save_daily_market_map(market_map: dict, path: str | Path) -> Path:
    """Atomically persist the locked map. Existing same-session maps are not overwritten."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        existing = json.loads(destination.read_text(encoding="utf-8"))
        if existing.get("session_date") == market_map.get("session_date"):
            raise FileExistsError("A daily market map already exists for this session; preserve the locked snapshot")
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(json.dumps(market_map, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, destination)
    return destination
