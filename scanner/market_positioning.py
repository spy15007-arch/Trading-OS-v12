"""Read-only market positioning and confluence calculations.

Directional futures labels are based on index-futures price and OI changes.
Option premium/OI patterns are clues only: they are not proof of writing or
of the position held by either side of an open contract.
"""
from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from typing import Any, Mapping, Sequence


def _number(value: Any) -> float | None:
    try:
        if value is None or str(value).strip() in {"", "-", "None"}:
            return None
        number = float(value)
        return number if isfinite(number) else None
    except (TypeError, ValueError):
        return None


def classify_futures_build_up(
    previous: Mapping[str, Any] | None,
    current: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Classify a futures observation pair using price and OI direction.

    Expected numeric keys: ltp and open_interest. No classification is made
    without both observations and positive prices/non-negative OI.
    """
    if not isinstance(previous, Mapping) or not isinstance(current, Mapping):
        return {"label": "INSUFFICIENT DATA", "price_change_pct": None,
                "oi_change": None, "oi_change_pct": None}
    old_price = _number(previous.get("ltp"))
    new_price = _number(current.get("ltp"))
    old_oi = _number(previous.get("open_interest"))
    new_oi = _number(current.get("open_interest"))
    if (old_price is None or new_price is None or old_price <= 0 or new_price <= 0
            or old_oi is None or new_oi is None or old_oi < 0 or new_oi < 0):
        return {"label": "INSUFFICIENT DATA", "price_change_pct": None,
                "oi_change": None, "oi_change_pct": None}

    price_change_pct = (new_price - old_price) / old_price * 100.0
    oi_change = new_oi - old_oi
    oi_change_pct = (oi_change / old_oi * 100.0) if old_oi > 0 else None
    if price_change_pct > 0 and oi_change > 0:
        label = "LONG BUILD-UP"
    elif price_change_pct < 0 and oi_change > 0:
        label = "SHORT BUILD-UP"
    elif price_change_pct > 0 and oi_change < 0:
        label = "SHORT COVERING"
    elif price_change_pct < 0 and oi_change < 0:
        label = "LONG UNWINDING"
    else:
        label = "NO CLEAR BUILD-UP"
    return {
        "label": label,
        "price_change_pct": round(price_change_pct, 4),
        "oi_change": int(oi_change) if oi_change.is_integer() else oi_change,
        "oi_change_pct": round(oi_change_pct, 4) if oi_change_pct is not None else None,
    }


def calculate_option_oi_metrics(
    current_contracts: Sequence[Mapping[str, Any]],
    previous_contracts: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Aggregate a single same-underlying/same-expiry option-chain snapshot."""
    previous_by_token = {
        str(item.get("token")): item
        for item in (previous_contracts or [])
        if isinstance(item, Mapping) and item.get("token") is not None
    }
    call_oi = put_oi = 0
    call_delta = put_delta = 0
    call_delta_known = put_delta_known = 0
    call_writing = put_writing = 0
    call_top: list[tuple[float, float]] = []
    put_top: list[tuple[float, float]] = []
    valid_count = 0

    for item in current_contracts or []:
        if not isinstance(item, Mapping):
            continue
        side = str(item.get("option_type", "")).upper()
        token = str(item.get("token", ""))
        strike = _number(item.get("strike"))
        oi = _number(item.get("open_interest"))
        ltp = _number(item.get("ltp"))
        quote_age = _number(item.get("quote_age_seconds"))
        if side not in {"CE", "PE"} or not token or strike is None or oi is None or oi < 0:
            continue
        if quote_age is not None and quote_age > 60:
            continue
        valid_count += 1
        if side == "CE":
            call_oi += int(oi)
            call_top.append((strike, oi))
        else:
            put_oi += int(oi)
            put_top.append((strike, oi))

        prior = previous_by_token.get(token)
        old_oi = _number(prior.get("open_interest")) if prior else None
        old_ltp = _number(prior.get("ltp")) if prior else None
        if old_oi is not None and (quote_age is None or quote_age <= 60):
            change = oi - old_oi
            if side == "CE":
                call_delta += int(change)
                call_delta_known += 1
            else:
                put_delta += int(change)
                put_delta_known += 1
            # A falling premium while OI rises is a possible writing pattern,
            # not proof of who initiated the trade.
            if ltp is not None and old_ltp is not None and change > 0 and ltp < old_ltp:
                if side == "CE":
                    call_writing += 1
                else:
                    put_writing += 1

    pcr = put_oi / call_oi if call_oi > 0 else None
    if call_delta_known == 0 or put_delta_known == 0:
        oi_bias = "INSUFFICIENT BASELINE"
    elif put_writing > call_writing:
        oi_bias = "POSSIBLE PUT-WRITING PRESSURE"
    elif call_writing > put_writing:
        oi_bias = "POSSIBLE CALL-WRITING PRESSURE"
    else:
        oi_bias = "MIXED / NO CLEAR WRITING PATTERN"

    return {
        "call_oi": call_oi,
        "put_oi": put_oi,
        "pcr": round(pcr, 4) if pcr is not None else None,
        "call_oi_change": call_delta if call_delta_known else None,
        "put_oi_change": put_delta if put_delta_known else None,
        "call_contracts_with_baseline": call_delta_known,
        "put_contracts_with_baseline": put_delta_known,
        "possible_call_writing_contracts": call_writing,
        "possible_put_writing_contracts": put_writing,
        "oi_bias": oi_bias,
        "valid_contracts": valid_count,
        "top_call_oi_strikes": [
            {"strike": strike, "open_interest": int(oi)}
            for strike, oi in sorted(call_top, key=lambda row: row[1], reverse=True)[:3]
        ],
        "top_put_oi_strikes": [
            {"strike": strike, "open_interest": int(oi)}
            for strike, oi in sorted(put_top, key=lambda row: row[1], reverse=True)[:3]
        ],
    }


def classify_vix_regime(level: Any) -> str:
    value = _number(level)
    if value is None or value <= 0:
        return "INSUFFICIENT DATA"
    if value < 15:
        return "LOW VOLATILITY"
    if value < 20:
        return "NORMAL VOLATILITY"
    if value < 25:
        return "ELEVATED VOLATILITY"
    return "HIGH VOLATILITY"


def build_market_confluence(
    *,
    price_trend: str | None,
    vix_regime: str | None,
    futures_label: str | None,
    option_oi_bias: str | None,
    institutional_bias: str | None,
) -> dict[str, Any]:
    """Combine five separately labelled evidence groups; VIX is risk-only."""
    required = {
        "price_trend": price_trend,
        "vix_regime": vix_regime,
        "futures": futures_label,
        "options": option_oi_bias,
        "institutional": institutional_bias,
    }
    missing = [name for name, value in required.items()
               if value is None or not str(value).strip()
               or str(value).upper().startswith("INSUFFICIENT")]
    if missing:
        return {
            "status": "INSUFFICIENT DATA",
            "missing": missing,
            "bullish_votes": 0,
            "bearish_votes": 0,
            "risk_regime": vix_regime or "INSUFFICIENT DATA",
            "directional_note": "All five evidence groups must be available; India VIX is risk context, not a directional vote.",
        }

    bullish = bearish = 0
    trend = str(price_trend).upper()
    if trend in {"BULLISH", "UP"}:
        bullish += 1
    elif trend in {"BEARISH", "DOWN"}:
        bearish += 1

    futures = str(futures_label).upper()
    if futures in {"LONG BUILD-UP", "SHORT COVERING"}:
        bullish += 1
    elif futures in {"SHORT BUILD-UP", "LONG UNWINDING"}:
        bearish += 1

    options = str(option_oi_bias).upper()
    if "PUT-WRITING" in options:
        bullish += 1
    elif "CALL-WRITING" in options:
        bearish += 1

    institutions = str(institutional_bias).upper()
    if institutions in {"BULLISH", "NET LONG", "NET BUYING"}:
        bullish += 1
    elif institutions in {"BEARISH", "NET SHORT", "NET SELLING"}:
        bearish += 1

    if bullish >= 3 and bearish == 0:
        status = "BULLISH CONFIRMATION"
    elif bearish >= 3 and bullish == 0:
        status = "BEARISH CONFIRMATION"
    else:
        status = "MIXED EVIDENCE"

    return {
        "status": status,
        "missing": [],
        "bullish_votes": bullish,
        "bearish_votes": bearish,
        "risk_regime": str(vix_regime).upper(),
        "directional_note": "Research confirmation only; option premium/OI patterns are clues, not proof of writing.",
    }
