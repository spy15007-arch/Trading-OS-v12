from __future__ import annotations

import pytest

from scanner.live.angelone import (
    build_index_spot_token_map,
    build_shared_subscription_map,
)


def index_row(exchange: str, name: str, symbol: str, token: str) -> dict:
    return {
        "exch_seg": exchange,
        "name": name,
        "symbol": symbol,
        "token": token,
        "instrumenttype": "AMXIDX",
    }


def test_resolves_all_four_shared_index_spot_tokens_from_master():
    records = [
        index_row("NSE", "NIFTY 50", "NIFTY", "99926000"),
        index_row("NSE", "NIFTY BANK", "BANKNIFTY", "99926009"),
        index_row("BSE", "SENSEX", "SENSEX", "99919000"),
        index_row("NSE", "INDIA VIX", "INDIA VIX", "99926017"),
    ]

    result = build_index_spot_token_map(records)

    assert result == {
        1: {
            "99926000": "NIFTY",
            "99926009": "BANKNIFTY",
            "99926017": "INDIA VIX",
        },
        3: {"99919000": "SENSEX"},
    }


def test_combines_stock_and_index_tokens_into_one_exchange_map():
    records = [
        index_row("NSE", "NIFTY 50", "NIFTY", "99926000"),
        index_row("NSE", "NIFTY BANK", "BANKNIFTY", "99926009"),
        index_row("BSE", "SENSEX", "SENSEX", "99919000"),
        index_row("NSE", "INDIA VIX", "INDIA VIX", "99926017"),
    ]

    exchange_map, labels = build_shared_subscription_map(
        {"AAA.NS": "101", "BBB.NS": "102"},
        records,
    )

    assert exchange_map[1]["101"] == "AAA.NS"
    assert exchange_map[1]["102"] == "BBB.NS"
    assert exchange_map[1]["99926000"] == "NIFTY"
    assert exchange_map[1]["99926017"] == "INDIA VIX"
    assert exchange_map[3]["99919000"] == "SENSEX"
    assert labels["101"] == "AAA.NS"
    assert labels["99919000"] == "SENSEX"
    assert sum(len(items) for items in exchange_map.values()) == 6


def test_missing_required_index_token_fails_closed():
    records = [
        index_row("NSE", "NIFTY 50", "NIFTY", "99926000"),
        index_row("NSE", "NIFTY BANK", "BANKNIFTY", "99926009"),
        index_row("BSE", "SENSEX", "SENSEX", "99919000"),
    ]

    with pytest.raises(RuntimeError, match="INDIA VIX"):
        build_index_spot_token_map(records)


def test_combined_subscription_limit_is_enforced():
    records = [
        index_row("NSE", "NIFTY 50", "NIFTY", "99926000"),
        index_row("NSE", "NIFTY BANK", "BANKNIFTY", "99926009"),
        index_row("BSE", "SENSEX", "SENSEX", "99919000"),
        index_row("NSE", "INDIA VIX", "INDIA VIX", "99926017"),
    ]
    stocks = {f"STOCK{i}.NS": str(100000 + i) for i in range(1000)}

    with pytest.raises(RuntimeError, match="1000-token"):
        build_shared_subscription_map(stocks, records)
