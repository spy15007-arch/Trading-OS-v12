"""Read-only NSE FII/DII cash and participant-wise derivatives OI ingestion.

The NSE cash flow endpoint is provisional. Participant-wise OI is fetched from
NSE's published daily CSV archive. Failures are surfaced; data is never guessed.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

NSE_PAGE = "https://www.nseindia.com/reports/fii-dii/"
NSE_FII_DII_API = "https://www.nseindia.com/api/fiidiiTradeReact"
PARTICIPANT_OI_URLS = (
    "https://archives.nseindia.com/content/nsccl/fao_participant_oi_{date}.csv",
    "https://nsearchives.nseindia.com/content/nsccl/fao_participant_oi_{date}.csv",
)
DEFAULT_CACHE_DIR = Path.home() / ".trading_intelligence" / "angelone_shared" / "institutional"


def _number(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("₹", "")
    if text in {"", "-", "NA", "N/A", "None"}:
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if pd.notna(number) else None


def _iso_date(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    for fmt in ("%d-%b-%Y", "%d-%b-%y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw.upper(), fmt).date().isoformat()
        except ValueError:
            continue
    try:
        parsed = pd.to_datetime(raw, errors="coerce", dayfirst=True)
        return None if pd.isna(parsed) else parsed.date().isoformat()
    except (TypeError, ValueError):
        return None


def parse_fii_dii_cash(payload: Any) -> dict[str, Any]:
    """Normalize the official NSE FII/FPI and DII cash activity JSON."""
    rows = payload.get("data", payload) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("NSE FII/DII response is not a row list.")
    output: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        category = str(row.get("category") or row.get("categoryName") or row.get("investorType") or "").upper()
        if "DII" in category:
            label = "DII"
        elif "FII" in category or "FPI" in category:
            label = "FII/FPI"
        else:
            continue
        trade_date = _iso_date(row.get("date") or row.get("tradeDate") or row.get("tradedate"))
        buy = _number(row.get("buyValue") or row.get("buy_value") or row.get("buy"))
        sell = _number(row.get("sellValue") or row.get("sell_value") or row.get("sell"))
        net = _number(row.get("netValue") or row.get("net_value") or row.get("net"))
        if net is None and buy is not None and sell is not None:
            net = buy - sell
        if not trade_date or net is None:
            continue
        output[label] = {
            "date": trade_date,
            "buy_value_cr": buy,
            "sell_value_cr": sell,
            "net_value_cr": round(net, 2),
            "provisional": True,
        }
    if set(output) != {"FII/FPI", "DII"}:
        raise ValueError("NSE FII/DII response did not contain dated FII/FPI and DII net values.")
    if output["FII/FPI"]["date"] != output["DII"]["date"]:
        raise ValueError("NSE FII/FPI and DII cash-flow dates do not match.")
    return {"date": output["FII/FPI"]["date"], "cash": output, "source": "NSE_FII_DII_CASH_API"}


def _normalize_header(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def parse_participant_oi_csv(text: str, *, report_date: date) -> dict[str, Any]:
    """Normalize the NSE participant-wise OI CSV's index-futures fields."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("NSE participant OI CSV is empty.")
    frame = None
    for skiprows in range(5):
        try:
            candidate = pd.read_csv(StringIO(text), skiprows=skiprows)
        except (pd.errors.ParserError, UnicodeDecodeError):
            continue
        columns = {_normalize_header(column): column for column in candidate.columns}
        participant_col = next(
            (columns[key] for key in ("clienttype", "participant", "participanttype", "clientcategory") if key in columns),
            None,
        )
        if participant_col:
            frame = candidate
            break
    if frame is None:
        raise ValueError("Could not identify participant column in NSE participant OI CSV.")

    columns = {_normalize_header(column): column for column in frame.columns}
    long_col = next(
        (columns[key] for key in ("futureindexlong", "indexfuturelong", "indexfutlong") if key in columns),
        None,
    )
    short_col = next(
        (columns[key] for key in ("futureindexshort", "indexfutureshort", "indexfutshort") if key in columns),
        None,
    )
    if not long_col or not short_col:
        raise ValueError("NSE participant OI CSV lacks index-futures long/short columns.")

    optional_position_columns = {
        "index_call_long": ("optionindexcalllong", "indexoptioncalllong"),
        "index_call_short": ("optionindexcallshort", "indexoptioncallshort"),
        "index_put_long": ("optionindexputlong", "indexoptionputlong"),
        "index_put_short": ("optionindexputshort", "indexoptionputshort"),
    }
    resolved_optional = {
        label: next((columns[key] for key in aliases if key in columns), None)
        for label, aliases in optional_position_columns.items()
    }

    participants: dict[str, dict[str, int]] = {}
    for _, row in frame.iterrows():
        participant = str(row.get(participant_col, "")).strip().upper()
        label = "FII" if "FII" in participant or "FPI" in participant else (
            "DII" if "DII" in participant else participant
        )
        if label not in {"FII", "DII", "PRO", "CLIENT"}:
            continue
        long_value = _number(row.get(long_col))
        short_value = _number(row.get(short_col))
        if long_value is None or short_value is None:
            continue
        item = {
            "index_futures_long": int(long_value),
            "index_futures_short": int(short_value),
            "index_futures_net": int(long_value - short_value),
        }
        optional_values = {}
        for label_name, column_name in resolved_optional.items():
            value = _number(row.get(column_name)) if column_name else None
            optional_values[label_name] = int(value) if value is not None else None
        item.update(optional_values)
        call_long = optional_values.get("index_call_long")
        call_short = optional_values.get("index_call_short")
        put_long = optional_values.get("index_put_long")
        put_short = optional_values.get("index_put_short")
        if all(value is not None for value in (call_long, call_short, put_long, put_short)):
            item["index_options_long_total"] = call_long + put_long
            item["index_options_short_total"] = call_short + put_short
            item["index_options_net_total"] = (
                call_long + put_long - call_short - put_short
            )
        participants[label] = item
    if "FII" not in participants:
        raise ValueError("NSE participant OI CSV did not contain an FII/FPI row.")
    return {
        "date": report_date.isoformat(),
        "participants": participants,
        "source": "NSE_PARTICIPANT_WISE_OI_CSV",
    }


def institutional_direction(data: dict[str, Any] | None) -> str:
    """Derive a conservative institutional context from cash and FII futures."""
    if not isinstance(data, dict):
        return "INSUFFICIENT DATA"
    cash = data.get("cash") or {}
    fii_cash = _number((cash.get("FII/FPI") or {}).get("net_value_cr"))
    dii_cash = _number((cash.get("DII") or {}).get("net_value_cr"))
    participant = data.get("participant_oi") or {}
    fii_futures_net = _number(
        ((participant.get("participants") or {}).get("FII") or {}).get("index_futures_net")
    )

    cash_direction = None
    if fii_cash is not None and dii_cash is not None:
        if fii_cash > 0 and dii_cash > 0:
            cash_direction = "NET BUYING"
        elif fii_cash < 0 and dii_cash < 0:
            cash_direction = "NET SELLING"
        else:
            cash_direction = "DIVERGENT CASH FLOWS"

    futures_direction = None
    if fii_futures_net is not None:
        futures_direction = "BULLISH" if fii_futures_net > 0 else (
            "BEARISH" if fii_futures_net < 0 else "NEUTRAL"
        )

    if futures_direction in {"BULLISH", "BEARISH"} and cash_direction:
        cash_bullish = cash_direction == "NET BUYING"
        cash_bearish = cash_direction == "NET SELLING"
        if (futures_direction == "BULLISH" and cash_bearish) or (
            futures_direction == "BEARISH" and cash_bullish
        ) or cash_direction == "DIVERGENT CASH FLOWS":
            return "MIXED"
        return futures_direction
    if futures_direction:
        return futures_direction
    if cash_direction in {"NET BUYING", "NET SELLING"}:
        return cash_direction
    return "INSUFFICIENT DATA"


def fetch_institutional_data(
    *,
    cache_dir: str | Path | None = None,
    as_of: date | None = None,
    session: Any | None = None,
    lookback_days: int = 7,
) -> dict[str, Any]:
    """Fetch latest NSE cash flows and nearest available participant OI archive."""
    target = as_of or date.today()
    output_dir = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    client = session or requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128 Safari/537.36",
        "Accept": "application/json,text/plain,*/*",
        "Referer": NSE_PAGE,
    }
    bootstrap = client.get(NSE_PAGE, headers=headers, timeout=(8, 20))
    bootstrap.raise_for_status()
    response = client.get(NSE_FII_DII_API, headers=headers, timeout=(8, 20))
    response.raise_for_status()
    cash_data = parse_fii_dii_cash(response.json())

    participant_data = None
    errors = []
    for offset in range(max(1, int(lookback_days))):
        report_date = target - timedelta(days=offset)
        for url_template in PARTICIPANT_OI_URLS:
            url = url_template.format(date=report_date.strftime("%d%m%Y"))
            try:
                report = client.get(url, headers=headers, timeout=(8, 20))
                if report.status_code == 404:
                    continue
                report.raise_for_status()
                participant_data = parse_participant_oi_csv(
                    report.text, report_date=report_date
                )
                break
            except (requests.RequestException, ValueError) as exc:
                errors.append(f"{report_date.isoformat()}: {type(exc).__name__}")
                continue
        if participant_data is not None:
            break

    result = {
        "updated_at_ist": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(),
        "cash": cash_data["cash"],
        "cash_date": cash_data["date"],
        "cash_source": cash_data["source"],
        "cash_provisional": True,
        "participant_oi": participant_data,
        "participant_oi_error": None if participant_data else (
            "No participant-wise OI CSV could be downloaded for the recent dates."
        ),
    }
    result["institutional_bias"] = institutional_direction(result)

    history_path = output_dir / "cash_history.csv"
    new_rows = [
        {"date": value["date"], "category": key, "net_value_cr": value["net_value_cr"],
         "buy_value_cr": value.get("buy_value_cr"), "sell_value_cr": value.get("sell_value_cr"),
         "provisional": True}
        for key, value in result["cash"].items()
    ]
    if history_path.exists():
        try:
            old = pd.read_csv(history_path)
        except (OSError, pd.errors.ParserError, UnicodeDecodeError):
            old = pd.DataFrame()
    else:
        old = pd.DataFrame()
    history = pd.concat([old, pd.DataFrame(new_rows)], ignore_index=True)
    if not history.empty:
        history = history.drop_duplicates(["date", "category"], keep="last").sort_values("date").tail(120)
        history.to_csv(history_path, index=False)

    participant_history_path = output_dir / "participant_oi_history.csv"
    participant_changes = {}
    if participant_data:
        participant_rows = [
            {
                "date": participant_data["date"],
                "participant": name,
                **values,
            }
            for name, values in participant_data.get("participants", {}).items()
        ]
        if participant_history_path.exists():
            try:
                old_participant = pd.read_csv(participant_history_path)
            except (OSError, pd.errors.ParserError, UnicodeDecodeError):
                old_participant = pd.DataFrame()
        else:
            old_participant = pd.DataFrame()
        participant_history = pd.concat(
            [old_participant, pd.DataFrame(participant_rows)], ignore_index=True
        )
        if not participant_history.empty:
            participant_history["date"] = pd.to_datetime(
                participant_history["date"], errors="coerce"
            ).dt.date.astype(str)
            participant_history = participant_history.drop_duplicates(
                ["date", "participant"], keep="last"
            ).sort_values(["date", "participant"]).tail(1000)
            for name in participant_data.get("participants", {}):
                rows = participant_history[
                    participant_history["participant"].astype(str).str.upper() == name.upper()
                ].sort_values("date")
                previous_rows = rows[rows["date"] < participant_data["date"]]
                current_row = rows[rows["date"] == participant_data["date"]]
                if not current_row.empty:
                    current_net = _number(current_row.iloc[-1].get("index_futures_net"))
                    prior_net = (
                        _number(previous_rows.iloc[-1].get("index_futures_net"))
                        if not previous_rows.empty else None
                    )
                    participant_changes[name] = {
                        "index_futures_net_change": (
                            current_net - prior_net
                            if current_net is not None and prior_net is not None else None
                        ),
                    }
            participant_history.to_csv(participant_history_path, index=False)

    result["participant_oi_changes"] = participant_changes
    result["cash_history_file"] = str(history_path)
    result["participant_oi_history_file"] = str(participant_history_path)
    latest_path = output_dir / "latest.json"
    temporary = latest_path.with_name(
        f"{latest_path.name}.{__import__('os').getpid()}.tmp"
    )
    temporary.write_text(json.dumps(result, indent=2), encoding="utf-8")
    temporary.replace(latest_path)

    result["cache_file"] = str(latest_path)
    return result
