"""Reliable, rate-limit-aware market data downloader for Trading OS v12."""
from __future__ import annotations

import io
import time
from typing import Dict, Iterable, Optional

import pandas as pd
import requests
import yfinance as yf

NIFTY50_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv"
NIFTY_NEXT50_URL = "https://www.niftyindices.com/IndexConstituent/ind_niftynext50list.csv"
NIFTY_MIDCAP150_URL = "https://www.niftyindices.com/IndexConstituent/ind_niftymidcap150list.csv"
NIFTY_SMALLCAP250_URL = "https://www.niftyindices.com/IndexConstituent/ind_niftysmallcap250list.csv"
NIFTY_TOTAL_MARKET_URL = "https://www.niftyindices.com/IndexConstituent/ind_niftytotalmarket_list.csv"
NIFTY_MICROCAP250_URLS = (
    "https://www.niftyindices.com/IndexConstituent/ind_niftymicrocap250_list.csv",
)

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
    ),
    "Accept": "text/csv,text/plain,*/*",
    "Referer": "https://www.niftyindices.com/",
}

OHLCV = ("Open", "High", "Low", "Close", "Volume")


def _clean_symbol(value) -> Optional[str]:
    symbol = str(value).strip().upper()

    if not symbol or symbol in {"NAN", "NONE", "NULL"}:
        return None

    return symbol.removesuffix(".NS")


def _read_constituents(url: str) -> list[str]:
    headers = dict(HTTP_HEADERS)
    if "nsearchives.nseindia.com" in url:
        headers["Referer"] = "https://www.nseindia.com/"

    response = requests.get(
        url,
        headers=headers,
        timeout=25,
    )
    response.raise_for_status()

    if not response.content:
        raise RuntimeError(f"Empty response from {url}")

    frame = pd.read_csv(io.BytesIO(response.content))

    symbol_col = next(
        (
            column
            for column in frame.columns
            if str(column).strip().upper() == "SYMBOL"
        ),
        None,
    )

    if symbol_col is None:
        raise RuntimeError(f"SYMBOL column missing from {url}")

    symbols = [_clean_symbol(value) for value in frame[symbol_col].tolist()]

    return list(
        dict.fromkeys(
            f"{symbol}.NS"
            for symbol in symbols
            if symbol
        )
    )


def get_nifty50_next50_symbols() -> list[str]:
    """Compatibility function: official Nifty 50 + Nifty Next 50."""
    nifty50 = _read_constituents(NIFTY50_URL)
    next50 = _read_constituents(NIFTY_NEXT50_URL)

    if not 45 <= len(nifty50) <= 55:
        raise RuntimeError(
            f"Unexpected Nifty 50 constituent count: {len(nifty50)}"
        )

    if not 45 <= len(next50) <= 55:
        raise RuntimeError(
            f"Unexpected Nifty Next 50 constituent count: {len(next50)}"
        )

    combined = list(dict.fromkeys(nifty50 + next50))

    if not 90 <= len(combined) <= 110:
        raise RuntimeError(
            f"Unexpected combined Nifty 100 count: {len(combined)}"
        )

    print(f"Nifty 100 universe loaded: {len(combined)} unique symbols")
    return combined


def get_nifty500_symbols() -> list[str]:
    """Official Nifty 50 + Next 50 + Midcap 150 + Smallcap 250 universe."""
    groups = [
        ("Nifty 50", NIFTY50_URL, 45, 55),
        ("Nifty Next 50", NIFTY_NEXT50_URL, 45, 55),
        ("Nifty Midcap 150", NIFTY_MIDCAP150_URL, 140, 160),
        ("Nifty Smallcap 250", NIFTY_SMALLCAP250_URL, 240, 260),
    ]

    combined: list[str] = []
    summary = []

    for name, url, minimum, maximum in groups:
        symbols = _read_constituents(url)

        if not minimum <= len(symbols) <= maximum:
            raise RuntimeError(
                f"Unexpected {name} constituent count: {len(symbols)}"
            )

        summary.append(f"{name}={len(symbols)}")
        combined.extend(symbols)

    unique = list(dict.fromkeys(combined))

    if not 480 <= len(unique) <= 520:
        raise RuntimeError(
            f"Unexpected combined Nifty 500 count: {len(unique)}"
        )

    print(
        "Nifty 500 universe loaded: "
        + ", ".join(summary)
        + f"; {len(unique)} unique symbols"
    )

    return unique



def _validate_total_market_count(symbols: list[str], source: str) -> None:
    """Warn on normal index-size drift; reject only implausible responses."""
    count = len(symbols)
    if not 500 <= count <= 1000:
        raise RuntimeError(
            f"Implausible Nifty Total Market constituent count from {source}: {count}"
        )
    if not 720 <= count <= 780:
        print(
            f"WARNING: Nifty Total Market count is {count} from {source}; "
            "outside the usual 720-780 review band. Keeping the official "
            "deduplicated constituent list for inspection."
        )


def get_nifty_total_market_symbols() -> list[str]:
    """Load NSE's official Nifty Total Market constituent universe.

    NSE's nominal index size is 750, but published constituent files can
    differ during index reviews and corporate actions. The official downloaded
    list is authoritative: warn on unusual counts, reject only implausible
    responses, and always deduplicate symbols.
    """
    primary_error = None
    try:
        symbols = _read_constituents(NIFTY_TOTAL_MARKET_URL)
        _validate_total_market_count(symbols, "consolidated constituent file")
        print(f"Nifty Total Market universe loaded: {len(symbols)} unique symbols")
        return symbols
    except Exception as exc:
        primary_error = exc
        print(
            "Consolidated Nifty Total Market list unavailable; "
            f"trying official Nifty 500 + Microcap 250 lists: {exc}"
        )

    try:
        nifty500 = get_nifty500_symbols()
        microcap = None
        microcap_errors = []
        for url in NIFTY_MICROCAP250_URLS:
            try:
                candidate = _read_constituents(url)
                if not 240 <= len(candidate) <= 260:
                    raise RuntimeError(
                        f"Unexpected Nifty Microcap 250 constituent count: {len(candidate)}"
                    )
                microcap = candidate
                break
            except Exception as exc:
                microcap_errors.append(f"{url}: {exc}")

        if microcap is None:
            raise RuntimeError(
                "All Nifty Microcap 250 constituent sources failed: "
                + " | ".join(microcap_errors)
            )

        overlap = set(nifty500).intersection(microcap)
        if overlap:
            raise RuntimeError(
                "Nifty Microcap 250 unexpectedly overlaps Nifty 500: "
                + ", ".join(sorted(overlap)[:15])
            )

        symbols = list(dict.fromkeys(nifty500 + microcap))
        _validate_total_market_count(symbols, "Nifty 500 + Microcap 250 component lists")
        print(
            "Nifty Total Market universe loaded from component indices: "
            f"Nifty 500={len(nifty500)}, Nifty Microcap 250={len(microcap)}, "
            f"{len(symbols)} unique symbols"
        )
        return symbols
    except Exception as fallback_error:
        raise RuntimeError(
            "Could not load the official Nifty Total Market universe. "
            f"Consolidated-list error: {primary_error}. "
            f"Component-list error: {fallback_error}"
        ) from fallback_error


def get_nse_equity_symbols(limit: int = 1800) -> list[str]:
    """Compatibility function; returns the expanded Nifty Total Market universe."""
    symbols = get_nifty_total_market_symbols()
    return symbols[:limit] if limit else symbols


def get_fno_symbols() -> list[str]:
    """Compatibility function for older scanner modules."""
    return get_nifty500_symbols()


def get_nse500() -> list[str]:
    """Compatibility function for older scanner modules."""
    return get_nifty500_symbols()


def _normalise_yf(
    frame: pd.DataFrame,
    ticker: Optional[str] = None,
) -> pd.DataFrame:
    if (
        frame is None
        or not isinstance(frame, pd.DataFrame)
        or frame.empty
    ):
        return pd.DataFrame()

    df = frame.copy()

    if isinstance(df.columns, pd.MultiIndex):
        if ticker:
            variants = {
                ticker,
                ticker.upper(),
                ticker.replace(".NS", ""),
                ticker.replace(".NS", "").upper(),
            }

            for level in range(df.columns.nlevels):
                values = {
                    str(value)
                    for value in df.columns.get_level_values(level)
                }

                match = next(
                    (value for value in variants if value in values),
                    None,
                )

                if match is not None:
                    try:
                        df = df.xs(
                            match,
                            axis=1,
                            level=level,
                            drop_level=True,
                        )
                        break
                    except (KeyError, ValueError, TypeError):
                        pass

        if isinstance(df.columns, pd.MultiIndex):
            known = {field.lower(): field for field in OHLCV}
            flattened = []

            for column in df.columns:
                parts = column if isinstance(column, tuple) else (column,)
                match = next(
                    (
                        known[str(part).lower()]
                        for part in parts
                        if str(part).lower() in known
                    ),
                    None,
                )
                flattened.append(
                    match or str(parts[0])
                )

            df.columns = flattened

    known = {field.lower(): field for field in OHLCV}

    df = df.rename(
        columns={
            column: known[str(column).strip().lower()]
            for column in df.columns
            if str(column).strip().lower() in known
        }
    )

    df = df.loc[:, ~df.columns.duplicated(keep="first")]

    if not all(column in df.columns for column in OHLCV):
        return pd.DataFrame()

    df = df.loc[:, list(OHLCV)].copy()

    for column in OHLCV:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.dropna(subset=list(OHLCV))

    return df.sort_index() if not df.empty else pd.DataFrame()


def _download_batch(
    batch: list[str],
    period: str,
    interval: str,
) -> dict[str, pd.DataFrame]:
    last_error = None

    for attempt in range(3):
        try:
            raw = yf.download(
                tickers=batch,
                period=period,
                interval=interval,
                group_by="ticker",
                auto_adjust=True,
                threads=False,
                progress=False,
                prepost=False,
                timeout=30,
            )

            output = {}

            for ticker in batch:
                frame = None

                if isinstance(raw, pd.DataFrame):
                    if isinstance(raw.columns, pd.MultiIndex):
                        for level in range(raw.columns.nlevels):
                            if ticker in {
                                str(value)
                                for value in raw.columns.get_level_values(level)
                            }:
                                try:
                                    frame = raw.xs(
                                        ticker,
                                        axis=1,
                                        level=level,
                                        drop_level=True,
                                    )
                                    break
                                except (
                                    KeyError,
                                    ValueError,
                                    TypeError,
                                ):
                                    pass

                    elif len(batch) == 1:
                        frame = raw

                normalized = _normalise_yf(frame, ticker)

                # Keep short but non-empty histories for diagnostics and let
                # download_all retry them with a longer lookback.
                if not normalized.empty:
                    output[ticker] = normalized

            return output

        except Exception as exc:
            last_error = exc
            message = str(exc).lower()

            wait = (
                5 * (2 ** attempt)
                if (
                    "rate" in message
                    or "429" in message
                    or "too many" in message
                )
                else 2 * (attempt + 1)
            )

            print(
                f"Download attempt {attempt + 1}/3 failed "
                f"for batch of {len(batch)}: {exc}"
            )

            if attempt < 2:
                time.sleep(wait)

    print(f"Batch abandoned after retries: {last_error}")
    return {}


def download_all(
    tickers: Iterable[str],
    period: str = "1y",
    interval: str = "1d",
    chunk: int = 10,
) -> Dict[str, pd.DataFrame]:
    cleaned = list(
        dict.fromkeys(
            str(ticker).strip()
            for ticker in (tickers or [])
            if str(ticker).strip()
        )
    )

    if not cleaned:
        print("No tickers supplied for download.")
        return {}

    chunk = max(1, min(int(chunk or 10), 15))
    results: Dict[str, pd.DataFrame] = {}

    print(
        f"Downloading {len(cleaned)} symbols "
        f"in serial batches of up to {chunk}..."
    )

    for start in range(0, len(cleaned), chunk):
        batch = cleaned[start:start + chunk]
        results.update(_download_batch(batch, period, interval))

        print(
            f"Progress: {min(start + len(batch), len(cleaned))}"
            f"/{len(cleaned)} | Histories received: {len(results)}"
        )

        if start + chunk < len(cleaned):
            time.sleep(2.0)

    # A successful multi-ticker response can still omit individual symbols.
    # Retry those symbols one at a time before reporting them as unavailable.
    missing = [
        ticker for ticker in cleaned
        if ticker not in results or len(results[ticker]) < 220
    ]
    if missing:
        print(
            f"Retrying {len(missing)} symbols with individual downloads "
            "to recover missing/short histories..."
        )

    recovered = []
    still_missing = []

    for index, ticker in enumerate(missing, 1):
        best_short = results.get(ticker, pd.DataFrame())
        single = _download_batch([ticker], period, interval)
        frame = single.get(ticker)
        if frame is not None and len(frame) > len(best_short):
            best_short = frame

        if frame is not None and len(frame) >= 220:
            results[ticker] = frame
            recovered.append(ticker)
            print(
                f"Individual retry recovered {ticker} "
                f"({len(frame)} sessions; {index}/{len(missing)})."
            )
        else:
            # A one-year response can be short because of listing history or
            # provider gaps. Request two years before declaring the symbol missing.
            fallback_period = "2y" if period == "1y" else period
            fallback = _download_batch(
                [ticker],
                fallback_period,
                interval,
            )
            frame = fallback.get(ticker)
            if frame is not None and len(frame) > len(best_short):
                best_short = frame

            if frame is not None and len(frame) >= 220:
                results[ticker] = frame
                recovered.append(ticker)
                print(
                    f"Extended-history retry recovered {ticker} "
                    f"({len(frame)} sessions; {index}/{len(missing)})."
                )
            else:
                # Some yfinance batch responses omit single symbols. Its
                # Ticker.history endpoint is a separate fallback path.
                try:
                    history = yf.Ticker(ticker).history(
                        period=fallback_period,
                        interval=interval,
                        auto_adjust=True,
                        actions=False,
                        timeout=30,
                    )
                    frame = _normalise_yf(history, ticker)
                except Exception as exc:
                    print(f"Ticker.history fallback failed for {ticker}: {exc}")
                    frame = pd.DataFrame()

                if frame is not None and len(frame) > len(best_short):
                    best_short = frame

                if frame is not None and len(frame) >= 220:
                    results[ticker] = frame
                    recovered.append(ticker)
                    print(
                        f"Ticker.history fallback recovered {ticker} "
                        f"({len(frame)} sessions; {index}/{len(missing)})."
                    )
                else:
                    still_missing.append(ticker)
                    if best_short is not None and not best_short.empty:
                        results[ticker] = best_short
                        print(
                            f"Insufficient history for {ticker}: "
                            f"{len(best_short)} valid bars after retries "
                            f"({index}/{len(missing)})."
                        )
                    else:
                        results.pop(ticker, None)
                        print(
                            f"All retries failed for {ticker} "
                            f"({index}/{len(missing)})."
                        )

        if index < len(missing):
            time.sleep(1.0)

    if recovered:
        print(
            f"Recovered {len(recovered)} symbols individually: "
            + ", ".join(recovered)
        )

    if still_missing:
        print(
            f"WARNING: {len(still_missing)} symbols still lack at least "
            "220 valid daily bars after retries: "
            + ", ".join(still_missing)
        )

    usable_count = sum(
        1 for ticker in cleaned
        if ticker in results and len(results[ticker]) >= 220
    )
    print(
        f"Final usable-history coverage: {usable_count}/{len(cleaned)} symbols."
    )
    return results


def download_stock(
    symbol: str,
    period: str = "1y",
    interval: str = "1d",
) -> pd.DataFrame:
    symbol = str(symbol).strip()

    if not symbol:
        return pd.DataFrame()

    try:
        raw = yf.download(
            symbol,
            period=period,
            interval=interval,
            progress=False,
            auto_adjust=True,
            threads=False,
            timeout=30,
        )

        df = _normalise_yf(raw, symbol)

        if len(df) >= 1:
            return df

    except Exception as exc:
        print(f"Single-symbol download failed for {symbol}: {exc}")

    return pd.DataFrame()


def download_index(
    symbol: str,
    period: str = "2y",
    interval: str = "1d",
) -> pd.DataFrame:
    return download_stock(
        symbol,
        period=period,
        interval=interval,
    )


def download_watchlist(
    watchlist: Iterable[str],
) -> dict[str, pd.DataFrame]:
    return download_all(
        watchlist,
        period="1y",
        interval="1d",
        chunk=10,
    )
