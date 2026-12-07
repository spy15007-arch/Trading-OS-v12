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



def _read_json(path):
    import json
    from pathlib import Path

    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _tick_price_record(tick, now_utc):
    if not isinstance(tick, Mapping):
        return None
    stamp_ms = _number(tick.get("exchange_timestamp"))
    raw_price = _number(tick.get("last_traded_price"))
    raw_oi = _number(tick.get("open_interest"))
    if stamp_ms is None or raw_price is None or raw_price <= 0:
        return None
    try:
        stamp = datetime.fromtimestamp(stamp_ms / 1000.0, tz=timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None
    age = (now_utc - stamp).total_seconds()
    price = raw_price / 100.0
    return {
        "ltp": price,
        "open_interest": raw_oi,
        "exchange_timestamp": stamp.isoformat(),
        "age_seconds": max(0.0, age),
        "volume": _number(tick.get("volume_trade_for_the_day")),
        "close": (
            _number(tick.get("closed_price")) / 100.0
            if _number(tick.get("closed_price")) is not None else None
        ),
    }


def build_live_market_positioning(
    underlying: str,
    *,
    shared_dir=None,
    institutional_file=None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Read the single shared feed, OI snapshots and NSE institutional cache."""
    from pathlib import Path
    from scanner.live.institutional_flows import institutional_direction

    current_time = now_utc or datetime.now(timezone.utc)
    if current_time.tzinfo is None or current_time.utcoffset() is None:
        raise ValueError("now_utc must be timezone-aware.")
    current_time = current_time.astimezone(timezone.utc)
    home = Path.home()
    feed_dir = Path(shared_dir) if shared_dir else home / ".trading_intelligence" / "angelone_shared"
    data_dir = feed_dir / "options_oi"
    ticks_payload = _read_json(feed_dir / "latest_ticks.json")
    ticks = ticks_payload.get("ticks", [])
    tick_by_label = {
        str(item.get("symbol", "")).upper(): item
        for item in ticks if isinstance(item, dict)
    }
    canonical = str(underlying).upper().replace(" ", "")
    spot_label = {"NIFTY": "NIFTY", "BANKNIFTY": "BANKNIFTY", "SENSEX": "SENSEX"}.get(canonical)
    if spot_label is None:
        raise ValueError("Select NIFTY, BANKNIFTY or SENSEX.")

    spot = _tick_price_record(tick_by_label.get(spot_label), current_time)
    future_label = f"{canonical} FUTURES"
    future = _tick_price_record(tick_by_label.get(future_label), current_time)
    # Spot supplies price direction; traded volume is measured from the
    # corresponding front-month future because index spot instruments have no
    # meaningful traded-volume series.
    market_volume = (
        future["volume"]
        if future and future["age_seconds"] <= 120 and future["volume"] is not None
        else None
    )
    if (
        spot and spot["age_seconds"] <= 120 and spot["close"] and spot["close"] > 0
        and market_volume is not None and market_volume > 0
    ):
        day_change = (spot["ltp"] - spot["close"]) / spot["close"] * 100.0
        price_trend = "BULLISH" if day_change > 0 else ("BEARISH" if day_change < 0 else "NEUTRAL")
    else:
        day_change = None
        price_trend = "INSUFFICIENT DATA"

    vix = _tick_price_record(tick_by_label.get("INDIA VIX"), current_time)
    vix_regime = (
        classify_vix_regime(vix["ltp"])
        if vix and vix["age_seconds"] <= 120 else "INSUFFICIENT DATA"
    )

    history_payload = _read_json(feed_dir / "futures_history.json")
    history = history_payload.get("contracts", {}).get(future_label, [])
    futures_result = {"label": "INSUFFICIENT DATA", "price_change_pct": None, "oi_change": None, "oi_change_pct": None}
    if (future and future["age_seconds"] <= 120 and isinstance(history, list)
            and len(history) >= 2):
        previous = history[-2]
        latest_history = history[-1]
        if (isinstance(previous, dict) and isinstance(latest_history, dict)
                and str(previous.get("token")) == str(latest_history.get("token"))):
            futures_result = classify_futures_build_up(
                previous,
                {"ltp": future["ltp"], "open_interest": future["open_interest"]},
            )

    option_snapshot = None
    option_age = None
    if data_dir.exists():
        candidates = []
        for path in data_dir.glob(f"*_{canonical}_*.json"):
            snapshot = _read_json(path)
            current = snapshot.get("current") if isinstance(snapshot, dict) else None
            captured = current.get("captured_at_utc") if isinstance(current, dict) else None
            try:
                stamp = datetime.fromisoformat(str(captured).replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    continue
                age = (current_time - stamp.astimezone(timezone.utc)).total_seconds()
            except (TypeError, ValueError):
                continue
            if -5 <= age <= 120:
                candidates.append((stamp, age, snapshot))
        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            option_snapshot = candidates[0][2]
            option_age = candidates[0][1]

    if option_snapshot:
        current_snapshot = option_snapshot.get("current", {})
        previous_snapshot = option_snapshot.get("previous") or {}
        option_metrics = calculate_option_oi_metrics(
            current_snapshot.get("contracts", []),
            previous_snapshot.get("contracts", []),
        )
        option_context = {
            "source": option_snapshot.get("engine", "UNKNOWN"),
            "expiry": option_snapshot.get("expiry"),
            "captured_at_utc": current_snapshot.get("captured_at_utc"),
            "age_seconds": round(option_age, 1),
            **option_metrics,
        }
        option_bias = option_metrics["oi_bias"]
    else:
        option_context = {"oi_bias": "INSUFFICIENT DATA", "pcr": None}
        option_bias = "INSUFFICIENT DATA"

    institution_path = (
        Path(institutional_file) if institutional_file
        else home / ".trading_intelligence" / "angelone_shared" / "institutional" / "latest.json"
    )
    institutions = _read_json(institution_path)
    cash_date = institutions.get("cash_date")
    participant = institutions.get("participant_oi") or {}
    participant_date = participant.get("date")
    institutional_bias = institutional_direction(institutions)
    ist_date = current_time.astimezone(__import__("zoneinfo").ZoneInfo("Asia/Kolkata")).date()
    try:
        cash_age_days = (
            (ist_date - datetime.fromisoformat(str(cash_date)).date()).days
            if cash_date else None
        )
    except ValueError:
        cash_age_days = None
    try:
        participant_age_days = (
            (ist_date - datetime.fromisoformat(str(participant_date)).date()).days
            if participant_date else None
        )
    except ValueError:
        participant_age_days = None
    # Both cash flows and participant derivatives OI must be present and recent.
    if (
        cash_age_days is None or cash_age_days < 0 or cash_age_days > 7
        or participant_age_days is None or participant_age_days < 0 or participant_age_days > 7
    ):
        institutional_bias = "INSUFFICIENT DATA"

    confluence = build_market_confluence(
        price_trend=price_trend,
        vix_regime=vix_regime,
        futures_label=futures_result["label"],
        option_oi_bias=option_bias,
        institutional_bias=institutional_bias,
    )
    return {
        "underlying": canonical,
        "generated_at_utc": current_time.isoformat(),
        "price_trend": price_trend,
        "price_change_pct": round(day_change, 4) if day_change is not None else None,
        "price_volume": market_volume,
        "price_volume_source": future_label,
        "price_tick_age_seconds": round(spot["age_seconds"], 1) if spot else None,
        "vix_level": round(vix["ltp"], 2) if vix else None,
        "vix_regime": vix_regime,
        "vix_tick_age_seconds": round(vix["age_seconds"], 1) if vix else None,
        "futures": futures_result,
        "futures_tick_age_seconds": round(future["age_seconds"], 1) if future else None,
        "options": option_context,
        "institutional_bias": institutional_bias,
        "institutional_cash_date": cash_date,
        "participant_oi_date": participant_date,
        "cash_age_days": cash_age_days,
        "participant_oi_age_days": participant_age_days,
        "confluence": confluence,
    }
