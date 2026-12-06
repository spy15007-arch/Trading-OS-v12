"""Local scheduler helpers for read-only Angel One intraday scans."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from scanner.live.intraday_engine import scan_intraday_universe
from telegram_push import get_credentials, send_telegram_message

IST = ZoneInfo("Asia/Kolkata")


def run_intraday_scan(builder, expected_symbols: int, mode: str, connection: str, output_dir: Path) -> dict:
    """Run one scheduled scan from completed 5-minute candles and persist reports."""
    now = datetime.now(IST)
    candles = builder.to_frame(completed_before=now)
    candidates, diagnostics, summary = scan_intraday_universe(
        candles,
        expected_symbols=expected_symbols,
        as_of=now,
    )
    health = builder.status()
    if connection != "CONNECTED" or health["status"] != "RECEIVING":
        candidates = []
        summary["scan_status"] = "INCOMPLETE"
        summary["block_reason"] = (
            "WEBSOCKET_NOT_CONNECTED" if connection != "CONNECTED" else "LIVE_FEED_STALE"
        )
        summary["candidate_count"] = 0

    summary["scan_mode"] = mode
    summary["connection"] = connection
    summary["feed_status"] = health["status"]
    summary["last_tick_age_seconds"] = health["last_tick_age_seconds"]

    scan_dir = output_dir / "intraday"
    scan_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{now.date().isoformat()}_{mode.lower()}"
    candidates_path = scan_dir / f"{stem}_candidates.csv"
    diagnostics_path = scan_dir / f"{stem}_diagnostics.csv"
    events_path = scan_dir / f"{stem}_events.csv"
    summary_path = scan_dir / f"{stem}_summary.json"
    report_path = scan_dir / f"{stem}.md"

    pd.DataFrame(candidates).to_csv(candidates_path, index=False)
    pd.DataFrame(diagnostics).to_csv(diagnostics_path, index=False)
    pd.DataFrame(summary.get("events", [])).to_csv(events_path, index=False)
    temporary = summary_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    temporary.replace(summary_path)

    lines = [
        f"# Stock Radar — {mode}",
        "",
        f"- Time: {now.strftime('%Y-%m-%d %H:%M:%S %Z')}",
        f"- Status: {summary['scan_status']}",
        f"- Feed: {connection} / {health['status']}",
        f"- Recent-tick coverage: {summary['coverage_pct']:.1f}%",
        f"- Candidates: {len(candidates)}",
        f"- Event alerts: {summary['event_count']}",
        "",
    ]
    if summary["scan_status"] != "COMPLETE":
        lines.extend([
            "## Shortlist suppressed",
            "",
            f"Reason: {summary.get('block_reason', 'RECENT_TICK_COVERAGE_BELOW_THRESHOLD')}",
            "No candidate should be treated as valid from an incomplete feed.",
            "",
        ])
    elif not candidates:
        lines.append("No candidates met the intraday rules. No-trade is valid.")
    else:
        for rank, row in enumerate(candidates[:20], 1):
            lines.extend([
                f"## {rank}. {row['symbol']} — {row['setup']} — score {row['score']}",
                f"- Price INR {row['price']:.2f}; OR high INR {row['opening_range_high']:.2f}; "
                f"VWAP INR {row['vwap']:.2f}; RVOL {row['relative_volume']:.2f}",
                f"- Entry ref INR {row['entry_reference']:.2f}; SL ref INR {row['stop_reference']:.2f}; "
                f"T1 INR {row['target_1_reference']:.2f}; T2 INR {row['target_2_reference']:.2f}; "
                f"T3 INR {row['target_3_reference']:.2f}; risk {row['risk_pct']:.2f}%",
                "",
            ])
    for alert in summary.get("events", [])[:20]:
        lines.append(
            f"- EVENT {alert['symbol']} | {alert['severity']} | {alert['headline']} "
            f"| Day change {alert['day_change_pct']:+.2f}% | {alert['note']}"
        )
    lines.extend([
        "",
        "5-minute live broker data; references only, not automatic orders or guaranteed fills.",
        "Potential liquidity-sweep labels describe OHLCV patterns only and do not establish intent.",
    ])
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    token, chat_id = get_credentials()
    if token and chat_id:
        message_lines = [
            f"STOCK RADAR — {mode}",
            f"Status: {summary['scan_status']} | Recent-tick coverage: {summary['coverage_pct']:.1f}%",
            f"Candidates: {len(candidates)} | Events: {summary['event_count']}",
        ]
        for rank, row in enumerate(candidates[:15], 1):
            message_lines.append(
                f"{rank}. {row['symbol']} | {row['setup']} | Score {row['score']:.1f} "
                f"| INR {row['price']:.2f} | SL INR {row['stop_reference']:.2f}"
            )
        if not candidates:
            message_lines.append("No qualified intraday candidates. No-trade is valid.")
        if summary["scan_status"] != "COMPLETE":
            message_lines.append("WARNING: shortlist suppressed because feed health/coverage is incomplete.")
        send_telegram_message("\n".join(message_lines), token=token, chat_id=chat_id)

    print(
        f"{mode}: {summary['scan_status']} | coverage {summary['coverage_pct']:.1f}% | "
        f"candidates {len(candidates)} | events {summary['event_count']}",
        flush=True,
    )
    return summary
