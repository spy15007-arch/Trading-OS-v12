"""Conservative, optional Elliott impulse-wave candidate labelling.

Only confirmed swing pivots are considered. A rule-valid sequence is still a
candidate interpretation, not a forecast or trading signal. Ambiguous or
incomplete structures are explicitly returned as UNCLEAR.
"""
from __future__ import annotations

from datetime import datetime
from typing import Iterable

SUPPORTED_TIMEFRAMES = ("1d", "4h", "1h")


def _parse_confirmed_timestamp(value: object) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError):
        return None
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        return None
    return stamp


def _normalise_pivots(points: Iterable[dict], timeframe: str) -> list[dict]:
    pivots = []
    for point in points:
        if point.get("timeframe") != timeframe:
            continue
        if point.get("kind") not in {"SUPPORT", "RESISTANCE"}:
            continue
        if point.get("time") is None or point.get("confirmation_time") is None:
            continue
        try:
            price = float(point["price"])
            pivot_time = _parse_confirmed_timestamp(point["time"])
            confirmation_time = _parse_confirmed_timestamp(point["confirmation_time"])
            if (
                price <= 0
                or pivot_time is None
                or confirmation_time is None
                or confirmation_time <= pivot_time
            ):
                continue
            pivots.append({
                "kind": point["kind"],
                "price": price,
                "time": str(point["time"]),
                "confirmation_time": str(point["confirmation_time"]),
                "timeframe": timeframe,
                "_time_order": pivot_time,
                "_confirmation_order": confirmation_time,
            })
        except (KeyError, TypeError, ValueError):
            continue
    # An outside candle can qualify as both a swing high and low at the same
    # timestamp. Such a bar cannot establish chronological wave order, so drop
    # every pivot at that timestamp rather than inventing a sequence.
    counts: dict[str, int] = {}
    for pivot in pivots:
        counts[pivot["_time_order"]] = counts.get(pivot["_time_order"], 0) + 1
    pivots = [pivot for pivot in pivots if counts[pivot["_time_order"]] == 1]
    return sorted(pivots, key=lambda item: item["_time_order"])


def _alternating(pivots: list[dict]) -> list[dict]:
    """Collapse adjacent same-kind pivots, retaining the more extreme pivot."""
    result: list[dict] = []
    for pivot in pivots:
        if not result or result[-1]["kind"] != pivot["kind"]:
            result.append(pivot)
            continue
        previous = result[-1]
        more_extreme = (
            pivot["price"] > previous["price"]
            if pivot["kind"] == "RESISTANCE"
            else pivot["price"] < previous["price"]
        )
        if more_extreme:
            result[-1] = pivot
    return result


def _validate_impulse(sequence: list[dict]) -> tuple[str, list[dict]] | None:
    if len(sequence) != 6:
        return None
    kinds = [item["kind"] for item in sequence]
    prices = [item["price"] for item in sequence]
    if kinds == ["SUPPORT", "RESISTANCE", "SUPPORT", "RESISTANCE", "SUPPORT", "RESISTANCE"]:
        direction = "BULLISH"
        wave1, wave2, wave3, wave4, wave5 = (
            prices[1] - prices[0], prices[1] - prices[2],
            prices[3] - prices[2], prices[3] - prices[4],
            prices[5] - prices[4],
        )
        valid = (
            prices[2] > prices[0]       # wave 2 does not retrace beyond wave 1 origin
            and prices[3] > prices[1]   # wave 3 extends beyond wave 1
            and wave3 > min(wave1, wave5)  # wave 3 is not the shortest motive wave
            and prices[4] > prices[1]   # wave 4 does not overlap wave 1 territory
        )
    elif kinds == ["RESISTANCE", "SUPPORT", "RESISTANCE", "SUPPORT", "RESISTANCE", "SUPPORT"]:
        direction = "BEARISH"
        wave1, wave2, wave3, wave4, wave5 = (
            prices[0] - prices[1], prices[2] - prices[1],
            prices[2] - prices[3], prices[4] - prices[3],
            prices[4] - prices[5],
        )
        valid = (
            prices[2] < prices[0]
            and prices[3] < prices[1]
            and wave3 >= min(wave1, wave5)
            and prices[4] < prices[1]
        )
    else:
        return None
    if not valid or min(wave1, wave2, wave3, wave4, wave5) <= 0:
        return None
    labelled = []
    for index, pivot in enumerate(sequence):
        labelled.append({
            **{key: value for key, value in pivot.items() if not key.startswith("_")},
            "wave_label": "0" if index == 0 else str(index),
        })
    return direction, labelled


def analyse_elliott_candidates(
    swing_points: Iterable[dict],
    *,
    timeframes: tuple[str, ...] = SUPPORTED_TIMEFRAMES,
    max_alternates: int = 2,
) -> dict:
    """Return rule-checked candidate counts or UNCLEAR per supported timeframe."""
    if max_alternates < 1:
        raise ValueError("max_alternates must be at least one")
    output = {}
    all_points = list(swing_points)
    for timeframe in timeframes:
        pivots = _alternating(_normalise_pivots(all_points, timeframe))
        candidates = []
        for end in range(6, len(pivots) + 1):
            sequence = pivots[end - 6:end]
            validated = _validate_impulse(sequence)
            if validated is None:
                continue
            direction, labels = validated
            candidates.append({
                "timeframe": timeframe,
                "direction": direction,
                "status": "RULE_VALIDATED_CANDIDATE",
                "labels": labels,
                "start_time": labels[0]["time"],
                "end_time": labels[-1]["time"],
                "confirmed_through": max(labels, key=lambda item: _parse_confirmed_timestamp(item["confirmation_time"]))["confirmation_time"],
                "rules_checked": [
                    "wave 2 does not pass wave 1 origin",
                    "wave 3 extends beyond wave 1 and is not the shortest of waves 1, 3 and 5",
                    "wave 4 does not overlap wave 1 territory",
                ],
                "basis": "confirmed swing pivots and classical impulse constraints; heuristic interpretation, not a forecast or signal",
            })
        # Keep the most recent distinct sequences; never force a count.
        candidates.sort(key=lambda item: (item["end_time"], item["start_time"]), reverse=True)
        selected = candidates[:max_alternates]
        if not selected:
            output[timeframe] = {
                "status": "UNCLEAR",
                "direction": None,
                "candidates": [],
                "note": "No complete rule-valid impulse sequence from confirmed pivots",
            }
        else:
            output[timeframe] = {
                "status": "AMBIGUOUS_ALTERNATES" if len(selected) > 1 else "CANDIDATE",
                "direction": selected[0]["direction"] if len({x["direction"] for x in selected}) == 1 else None,
                "candidates": selected,
                "note": "Candidate counts only; alternates are retained and must not be treated as independent trade signals",
            }
    return {
        "enabled": True,
        "method": "confirmed swing pivots; classical impulse-rule validation",
        "timeframes": output,
        "disclaimer": "Elliott Wave is optional research context, not a prediction or standalone trade trigger. Counts remain UNCLEAR when evidence is incomplete or invalid.",
    }
