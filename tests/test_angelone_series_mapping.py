from scanner.live.angelone import build_symbol_token_map


def instrument(symbol, token, *, exchange="NSE", instrumenttype="", name=None):
    return {
        "exch_seg": exchange,
        "symbol": symbol,
        "token": token,
        "instrumenttype": instrumenttype,
        "name": name or symbol.rsplit("-", 1)[0],
    }


def test_maps_nse_eq_be_and_rr_and_leaves_dummy_unmapped():
    symbols = [
        "BAGMANE.NS", "BIRET.NS", "EMBASSY.NS",
        "OMNI.NS", "SIGMAADV.NS", "STLTECH.NS", "DUMMYINXGN.NS",
    ]
    instruments = [
        instrument("BAGMANE-RR", "763363", name="BAGMANE"),
        instrument("BIRET-RR", "2203", name="BIRET"),
        instrument("EMBASSY-RR", "9383", name="EMBASSY"),
        instrument("OMNI-BE", "760867", name="OMNI"),
        instrument("SIGMAADV-BE", "14797", name="SIGMAADV"),
        instrument("STLTECH-BE", "9313", name="STLTECH"),
    ]

    mapped, missing = build_symbol_token_map(symbols, instruments)

    assert len(mapped) == 6
    assert mapped["BAGMANE.NS"] == "763363"
    assert mapped["BIRET.NS"] == "2203"
    assert mapped["EMBASSY.NS"] == "9383"
    assert mapped["OMNI.NS"] == "760867"
    assert mapped["SIGMAADV.NS"] == "14797"
    assert mapped["STLTECH.NS"] == "9313"
    assert missing == ["DUMMYINXGN.NS"]


def test_prefers_eq_over_be_and_rr():
    mapped, missing = build_symbol_token_map(
        ["ABC.NS"],
        [
            instrument("ABC-RR", "300", name="ABC"),
            instrument("ABC-BE", "200", name="ABC"),
            instrument("ABC-EQ", "100", name="ABC"),
        ],
    )
    assert mapped == {"ABC.NS": "100"}
    assert missing == []


def test_rejects_non_nse_non_cash_unknown_series_and_invalid_instrument_type():
    mapped, missing = build_symbol_token_map(
        ["BSEONLY.NS", "FUTURE.NS", "ODDSERIES.NS", "BADTYPE.NS"],
        [
            instrument("BSEONLY-EQ", "1", exchange="BSE"),
            instrument("FUTURE-EQ", "2", exchange="NFO"),
            instrument("ODDSERIES-ZZ", "3"),
            instrument("BADTYPE-EQ", "4", instrumenttype="OPTIDX"),
        ],
    )
    assert mapped == {}
    assert missing == [
        "BSEONLY.NS", "FUTURE.NS", "ODDSERIES.NS", "BADTYPE.NS"
    ]


def test_rejects_ambiguous_tokens_at_same_best_priority():
    mapped, missing = build_symbol_token_map(
        ["ABC.NS"],
        [
            instrument("ABC-EQ", "100", name="ABC"),
            instrument("ABC-EQ", "101", name="ABC"),
        ],
    )
    assert mapped == {}
    assert missing == ["ABC.NS"]
