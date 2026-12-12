"""After-hours Angel One EOD radar runner.

Uses one authenticated SmartAPI read-only REST session for historical NSE daily
candles, then runs the existing Trading OS swing scorer. No WebSocket and no
order APIs are used. Progress is written locally for the Streamlit dashboard.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, time as clock_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from scanner.core.downloader import get_nifty50_next50_symbols, get_nifty_total_market_symbols
from scanner.live.angelone import AngelOneCredentials, load_shared_subscription_map, login_read_only
from scanner.live.eod_history import AngelOneDailyHistoryClient, MINIMUM_HISTORY_BARS
from scanner.core.scoring import score_stock
from run_scan import (
    MIN_HISTORY_BARS,
    REPORT_DIR,
    clean_result,
    final_quality_filter,
    print_results,
    remove_duplicates,
    save_data_coverage,
    save_reports,
    summarize_trade_outcomes,
)
from scanner.core.outcome_tracker import update_trade_outcomes
from scanner.stock_engine import inspect_universe

IST = ZoneInfo("Asia/Kolkata")
EOD_DIR = REPORT_DIR / "angelone_eod"
STATUS_FILE = EOD_DIR / "status.json"
LOCK_FILE = EOD_DIR / "runner.lock"
MAX_RESULTS = 30
MAX_HISTORY_AGE_DAYS = 5
EOD_MIN_COVERAGE = 0.95


def write_status(**updates) -> dict:
    """Persist progress without letting transient Windows file locks abort the scan."""
    previous = {}
    try:
        EOD_DIR.mkdir(parents=True, exist_ok=True)
        try:
            previous = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = {}
    except OSError as exc:
        print(f"STATUS UPDATE WARNING: could not prepare status directory: {exc}", flush=True)

    previous.update(updates)
    previous["updated_at_ist"] = datetime.now(IST).isoformat()
    temporary = STATUS_FILE.with_name(
        f"{STATUS_FILE.name}.{os.getpid()}.{time.time_ns()}.tmp"
    )
    try:
        temporary.write_text(json.dumps(previous, indent=2), encoding="utf-8")
        for attempt in range(5):
            try:
                # A unique same-directory temp file avoids collisions between
                # stale/concurrent writers; retries handle transient Windows locks.
                os.replace(temporary, STATUS_FILE)
                return previous
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.1 * (2 ** attempt))
    except OSError as exc:
        # Status is only progress telemetry. A locked status file must not
        # discard hundreds of successfully cached/fetched daily histories.
        print(
            f"STATUS UPDATE WARNING: could not publish {STATUS_FILE}: "
            f"{type(exc).__name__}: {exc}",
            flush=True,
        )
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    return previous


def latest_completed_as_of(now: datetime) -> datetime:
    """Exclude today's partial daily candle while the NSE cash session is open."""
    current = now.astimezone(IST)
    cash_session = (
        current.weekday() < 5
        and clock_time(9, 15) <= current.time() < clock_time(15, 45)
    )
    return current - timedelta(days=1) if cash_session else current


def market_regime_from_history(benchmark: pd.DataFrame) -> str:
    if benchmark is None or len(benchmark) < 220 or "Close" not in benchmark:
        return "UNKNOWN"
    close = pd.to_numeric(benchmark["Close"], errors="coerce").dropna()
    if len(close) < 220:
        return "UNKNOWN"
    ema20 = close.ewm(span=20, adjust=False).mean().iloc[-1]
    ema50 = close.ewm(span=50, adjust=False).mean().iloc[-1]
    ema200 = close.ewm(span=200, adjust=False).mean().iloc[-1]
    price = float(close.iloc[-1])
    positives = sum((price > ema20, ema20 > ema50, ema50 > ema200, price > ema200))
    return "BULLISH" if positives >= 3 else ("NEUTRAL" if positives == 2 else "BEARISH")


def classify_scan_status(valid_count: int, coverage: float, core_missing: list[str]) -> str:
    """Distinguish a usable partial-universe scan from a failed/empty scan."""
    if valid_count <= 0:
        return "INCOMPLETE"
    if coverage >= EOD_MIN_COVERAGE and not core_missing:
        return "COMPLETE"
    return "PARTIAL"


def classify_history_quality(valid_bars: int, fresh_enough: bool) -> str:
    """Keep insufficient IPO history distinct from stale or invalid market data."""
    if not fresh_enough:
        return "INVALID_OR_STALE"
    if valid_bars < MIN_HISTORY_BARS:
        return "INSUFFICIENT_HISTORY"
    return "VALID"


def _pid_is_running(pid: int) -> bool:
    """Return whether a local process exists; permission denial means it may be alive."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (ProcessLookupError, OSError):
        return False


def acquire_lock() -> None:
    EOD_DIR.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists():
        age = time.time() - LOCK_FILE.stat().st_mtime
        try:
            lock_data = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
            owner_pid = int(lock_data.get("pid", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            owner_pid = 0

        # A dead owner is definitive evidence of an interrupted run. Reclaim
        # immediately so cached symbol histories can be resumed without waiting
        # for the two-hour age-out. A live PID keeps the lock conservatively.
        if owner_pid and not _pid_is_running(owner_pid):
            LOCK_FILE.unlink()
        elif age >= 2 * 60 * 60:
            LOCK_FILE.unlink()
        else:
            raise RuntimeError("An after-hours EOD radar run already appears to be active.")
    with LOCK_FILE.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps({"pid": os.getpid(), "started_at_ist": datetime.now(IST).isoformat()}))


def main() -> int:
    now = datetime.now(IST)
    as_of = latest_completed_as_of(now)
    acquire_lock()
    api = None
    credentials = None
    write_status(
        state="RUNNING",
        phase="INITIALISING",
        connection="NOT_CONNECTED",
        data_provider="ANGELONE_SMARTAPI_HISTORICAL",
        scan_mode="AFTER_HOURS_EOD",
        started_at_ist=now.isoformat(),
        data_cutoff_date=as_of.date().isoformat(),
        processed=0,
        total=0,
        valid=0,
        cache_hits=0,
        api_requests=0,
        insufficient_history_count=0,
        invalid_or_stale_history_count=0,
        core_nifty100_missing=[],
        unavailable=0,
        current_symbol="",
        error=None,
    )

    try:
        write_status(phase="LOADING_UNIVERSE")
        core_symbols = get_nifty50_next50_symbols()
        symbols = get_nifty_total_market_symbols()
        _, stock_token_map, unmapped, index_tokens = load_shared_subscription_map()
        if len(stock_token_map) < 100:
            raise RuntimeError("Angel One equity token map is unexpectedly small.")
        nifty_token = index_tokens.get("NIFTY")
        if not nifty_token:
            raise RuntimeError("NIFTY 50 benchmark token is missing from the Angel One instrument master.")

        write_status(
            phase="AUTHENTICATING_READ_ONLY",
            universe_size=len(symbols),
            mapped_equities=len(stock_token_map),
            unmapped_symbols=unmapped,
            total=len(stock_token_map) + 1,
        )
        credentials = AngelOneCredentials.from_environment()
        api, _, _ = login_read_only(credentials)
        write_status(phase="FETCHING_NIFTY_BENCHMARK", connection="REST_AUTHENTICATED")

        client = AngelOneDailyHistoryClient(api)
        benchmark, benchmark_source = client.fetch_history(
            "NIFTY", nifty_token, force_refresh=True, as_of=as_of
        )
        benchmark = benchmark.loc[benchmark.index.date <= as_of.date()] if not benchmark.empty else benchmark
        if benchmark.empty or len(benchmark) < MINIMUM_HISTORY_BARS:
            raise RuntimeError(
                f"NIFTY benchmark history is insufficient ({len(benchmark)} daily candles)."
            )
        target_date = benchmark.index[-1].date()
        market_regime = market_regime_from_history(benchmark)
        if market_regime == "UNKNOWN":
            raise RuntimeError("NIFTY benchmark could not establish the market regime.")

        data_map: dict[str, pd.DataFrame] = {}
        diagnostics: list[dict] = []
        cache_hits = 0
        api_failures = 0
        insufficient_history = 0
        invalid_or_stale_history = 0
        mapped_items = list(stock_token_map.items())

        write_status(
            phase="FETCHING_EQUITY_DAILY_HISTORY",
            data_cutoff_date=target_date.isoformat(),
            total=len(mapped_items),
            benchmark_source=benchmark_source,
            benchmark_bars=len(benchmark),
        )

        for index, (symbol, token) in enumerate(mapped_items, 1):
            clean_symbol = str(symbol).upper().replace(".NS", "")
            write_status(
                phase="FETCHING_EQUITY_DAILY_HISTORY",
                processed=index - 1,
                current_symbol=clean_symbol,
                api_requests=client.request_count,
                cache_hits=cache_hits,
            )
            try:
                frame, source = client.fetch_history(
                    symbol, token, target_date=target_date, as_of=as_of
                )
            except Exception as exc:
                message = f"{type(exc).__name__}: {str(exc)[:240]}"
                if client._is_rate_limit_error(message):
                    raise RuntimeError(
                        "Angel One historical API rate limit was reached. "
                        "The run stopped safely; cached histories were preserved."
                    ) from exc
                api_failures += 1
                frame = client.read_cache(symbol, token)
                source = "CACHE_AFTER_REQUEST_ERROR"

            if not frame.empty:
                frame = frame.loc[frame.index.date <= target_date]
            last_date = frame.index[-1].date() if not frame.empty else None
            fresh_enough = (
                last_date is not None
                and 0 <= (target_date - last_date).days <= MAX_HISTORY_AGE_DAYS
            )
            if source.startswith("CACHE_"):
                cache_hits += 1

            history_quality = classify_history_quality(len(frame), fresh_enough)
            if history_quality == "VALID":
                data_map[symbol] = frame
                diagnostics.append({
                    "symbol": clean_symbol,
                    "status": history_quality,
                    "source": source,
                    "valid_bars": len(frame),
                    "last_date": last_date.isoformat(),
                })
            elif history_quality == "INSUFFICIENT_HISTORY":
                insufficient_history += 1
                diagnostics.append({
                    "symbol": clean_symbol,
                    "status": history_quality,
                    "source": source,
                    "valid_bars": len(frame),
                    "required_bars": MIN_HISTORY_BARS,
                    "last_date": last_date.isoformat(),
                })
            else:
                invalid_or_stale_history += 1
                diagnostics.append({
                    "symbol": clean_symbol,
                    "status": history_quality,
                    "source": source,
                    "valid_bars": len(frame),
                    "required_bars": MIN_HISTORY_BARS,
                    "last_date": last_date.isoformat() if last_date else "",
                })

            write_status(
                processed=index,
                valid=len(data_map),
                unavailable=(index - len(data_map)) + len(unmapped),
                cache_hits=cache_hits,
                api_requests=client.request_count,
                api_failures=api_failures,
                insufficient_history_count=insufficient_history,
                invalid_or_stale_history_count=invalid_or_stale_history,
                current_symbol=clean_symbol,
            )

        for symbol in unmapped:
            diagnostics.append({
                "symbol": str(symbol).replace(".NS", ""),
                "status": "UNMAPPED_ANGELONE_TOKEN",
                "source": "NONE",
                "valid_bars": 0,
                "last_date": "",
            })

        valid_count = len(data_map)
        coverage = valid_count / len(symbols) if symbols else 0.0
        core_missing = [symbol for symbol in core_symbols if symbol not in data_map]
        core_valid = len(core_symbols) - len(core_missing)
        coverage_text = f"{valid_count}/{len(symbols)} ({coverage:.1%}); NIFTY 100 {core_valid}/{len(core_symbols)}"
        coverage_diagnostics = save_data_coverage(symbols, data_map)

        results = []
        raw_setup_count = 0
        scan_status = classify_scan_status(valid_count, coverage, core_missing)
        if scan_status in {"COMPLETE", "PARTIAL"}:
            # Score every stock with verified, sufficiently long history. Missing
            # histories are excluded individually; they do not suppress valid peers.
            for symbol in symbols:
                frame = data_map.get(symbol)
                if frame is None or len(frame) < MIN_HISTORY_BARS:
                    continue
                try:
                    candidate = score_stock(data=frame, benchmark=benchmark, symbol=symbol)
                except Exception:
                    continue
                cleaned = clean_result(candidate, symbol)
                if cleaned:
                    results.append(cleaned)
            raw_setup_count = len(results)
            results = final_quality_filter(remove_duplicates(results))
            results.sort(key=lambda item: float(item.get("score", 0) or 0), reverse=True)
            results = results[:MAX_RESULTS]
            for rank, result in enumerate(results, 1):
                result["rank"] = rank
            histories = {
                key.replace(".NS", ""): value for key, value in data_map.items()
            }
            try:
                update_trade_outcomes(results, histories)
            except Exception as exc:
                print(f"Outcome tracker update skipped: {type(exc).__name__}: {exc}")

        engine_diagnostics, engine_alerts = inspect_universe(data_map, as_of=now)
        pd.DataFrame(engine_diagnostics).to_csv(REPORT_DIR / "stock_engine_diagnostics.csv", index=False)
        pd.DataFrame(engine_alerts).to_csv(REPORT_DIR / "stock_engine_alerts.csv", index=False)
        engine_summary = {
            "scan_status": scan_status,
            "stocks_in_universe": len(symbols),
            "valid_data_count": valid_count,
            "coverage_pct": round(coverage * 100, 2),
            "anomaly_count": len(engine_alerts),
            "generated_at_ist": now.isoformat(),
            "benchmark_status": "PASS",
            "data_provider": "ANGELONE_SMARTAPI_HISTORICAL",
            "data_as_of": target_date.isoformat(),
            "core_nifty100_valid": core_valid,
            "core_nifty100_total": len(core_symbols),
        }
        engine_summary_tmp = (REPORT_DIR / "stock_engine_summary.json").with_suffix(".json.tmp")
        engine_summary_tmp.write_text(json.dumps(engine_summary, indent=2), encoding="utf-8")
        engine_summary_tmp.replace(REPORT_DIR / "stock_engine_summary.json")

        summary = {
            **summarize_trade_outcomes(),
            "stocks_in_universe": len(symbols),
            "valid_data_count": valid_count,
            "raw_setup_count": raw_setup_count,
            "scan_mode": "AFTER_HOURS_EOD",
            **coverage_diagnostics,
        }
        save_reports(
            results if scan_status in {"COMPLETE", "PARTIAL"} else [],
            market_regime,
            scan_status,
            coverage_text,
            summary,
        )
        try:
            report_summary = json.loads((REPORT_DIR / "scan_summary.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report_summary = {}
        report_summary.update({
            "data_provider": "ANGELONE_SMARTAPI_HISTORICAL",
            "data_as_of": target_date.isoformat(),
            "benchmark_source": benchmark_source,
            "mapped_equities": len(stock_token_map),
            "unmapped_equities": len(unmapped),
            "core_nifty100_valid": core_valid,
            "core_nifty100_total": len(core_symbols),
            "core_nifty100_missing": core_missing,
            "insufficient_history_count": insufficient_history,
            "invalid_or_stale_history_count": invalid_or_stale_history,
            "minimum_coverage_required_pct": EOD_MIN_COVERAGE * 100,
            "historical_api_requests": client.request_count,
            "cache_hits": cache_hits,
            "api_failures": api_failures,
            "coverage_pct": round(coverage * 100, 2),
            "diagnostics_file": str(EOD_DIR / "diagnostics.csv"),
        })
        temporary = (REPORT_DIR / "scan_summary.json").with_suffix(".json.tmp")
        temporary.write_text(json.dumps(report_summary, indent=2), encoding="utf-8")
        temporary.replace(REPORT_DIR / "scan_summary.json")
        pd.DataFrame(diagnostics).to_csv(EOD_DIR / "diagnostics.csv", index=False)

        print_results(
            results if scan_status in {"COMPLETE", "PARTIAL"} else [],
            market_regime,
            scan_status,
            coverage_text,
        )
        final_state = scan_status
        write_status(
            state=final_state,
            phase="FINISHED",
            connection="REST_AUTHENTICATED",
            data_provider="ANGELONE_SMARTAPI_HISTORICAL",
            data_as_of=target_date.isoformat(),
            scan_status=scan_status,
            coverage_pct=round(coverage * 100, 2),
            stocks_in_universe=len(symbols),
            mapped_equities=len(stock_token_map),
            unmapped_equities=len(unmapped),
            valid=valid_count,
            qualified_count=len(results) if scan_status in {"COMPLETE", "PARTIAL"} else 0,
            missing_data_count=len(symbols) - valid_count,
            core_nifty100_missing_count=len(core_missing),
            core_nifty100_missing=core_missing,
            insufficient_history_count=insufficient_history,
            invalid_or_stale_history_count=invalid_or_stale_history,
            api_requests=client.request_count,
            cache_hits=cache_hits,
            api_failures=api_failures,
            unavailable=len(symbols) - valid_count,
            current_symbol="",
            error=None,
        )
        return 0 if scan_status in {"COMPLETE", "PARTIAL"} else 2

    except Exception as exc:
        message = f"{type(exc).__name__}: {str(exc)[:500]}"
        write_status(
            state="FAILED",
            phase="FAILED",
            connection="FAILED" if "AUTHENTICATED" not in str(exc).upper() else "REST_AUTHENTICATED",
            error=message,
            current_symbol="",
        )
        print(f"AFTER-HOURS RADAR FAILED: {message}", flush=True)
        return 1
    finally:
        if api is not None and credentials is not None:
            try:
                api.terminateSession(credentials.client_code)
                print("Angel One read-only REST session terminated.", flush=True)
            except Exception as exc:
                print(f"REST session cleanup warning: {type(exc).__name__}: {exc}", flush=True)
        try:
            LOCK_FILE.unlink(missing_ok=True)
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
