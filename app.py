"""Streamlit dashboard for the latest Trading OS v12 scan."""
import json
import signal
import subprocess
import sys
from datetime import datetime, time as clock_time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from scanner.market_positioning import build_live_market_positioning
from scanner.live.institutional_flows import fetch_institutional_data


REPORT_DIR = Path("reports")
REPORT_FILE = REPORT_DIR / "swing_scan.csv"
SUMMARY_FILE = REPORT_DIR / "scan_summary.json"
MAX_RESULTS = 30
APP_DIR = Path(__file__).resolve().parent
LIVE_DIR = APP_DIR / "reports" / "angelone_live"
LIVE_STATUS_FILE = LIVE_DIR / "feed_status.json"
SHARED_LIVE_STATUS_FILE = (
    Path.home() / ".trading_intelligence" / "angelone_shared" / "feed_status.json"
)
LIVE_RUNNER = APP_DIR / "run_angelone_feed.py"
EOD_DIR = APP_DIR / "reports" / "angelone_eod"
EOD_STATUS_FILE = EOD_DIR / "status.json"
EOD_RUNNER = APP_DIR / "run_after_hours_radar.py"
MSTOCK_SHARED_DIR = Path.home() / ".trading_intelligence" / "mstock_shared"
MSTOCK_STATUS_FILE = MSTOCK_SHARED_DIR / "feed_status.json"
MSTOCK_RUNNER = APP_DIR / "run_mstock_feed.py"


def read_equity_feed_status() -> dict:
    """Read the freshest copy of the shared feed heartbeat from either mirror."""
    candidates = []
    for status_path in (LIVE_STATUS_FILE, SHARED_LIVE_STATUS_FILE):
        if not status_path.is_file():
            continue
        try:
            payload = json.loads(status_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                continue
            stamp_text = payload.get("updated_at_ist")
            if stamp_text:
                stamp = datetime.fromisoformat(str(stamp_text))
                if stamp.tzinfo is None:
                    continue
            else:
                stamp = datetime.fromtimestamp(
                    status_path.stat().st_mtime, tz=ZoneInfo("Asia/Kolkata")
                )
            candidates.append((stamp, payload))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
    if not candidates:
        return {}
    return max(candidates, key=lambda item: item[0])[1]


def feed_heartbeat_is_active(status: dict, max_age_seconds: int = 25) -> bool:
    """Only treat a feed as running when its heartbeat is current."""
    if not isinstance(status, dict):
        return False
    connection = str(status.get("connection", "")).upper()
    if connection == "STOPPED":
        return False
    stamp_text = status.get("updated_at_ist")
    if not stamp_text:
        return False
    try:
        stamp = datetime.fromisoformat(str(stamp_text))
        if stamp.tzinfo is None:
            return False
        age = (datetime.now(stamp.tzinfo) - stamp).total_seconds()
        return -5 <= age <= max_age_seconds
    except (TypeError, ValueError, OverflowError):
        return False


def read_eod_status() -> dict:
    try:
        return json.loads(EOD_STATUS_FILE.read_text(encoding="utf-8")) if EOD_STATUS_FILE.exists() else {}
    except (OSError, json.JSONDecodeError):
        return {}


def eod_heartbeat_is_active(status: dict, max_age_seconds: int = 180) -> bool:
    if not isinstance(status, dict) or str(status.get("state", "")).upper() != "RUNNING":
        return False
    stamp_text = status.get("updated_at_ist")
    if not stamp_text:
        return False
    try:
        stamp = datetime.fromisoformat(str(stamp_text))
        if stamp.tzinfo is None:
            return False
        age = (datetime.now(stamp.tzinfo) - stamp).total_seconds()
        return -5 <= age <= max_age_seconds
    except (TypeError, ValueError, OverflowError):
        return False


st.set_page_config(page_title="Trading OS v12", page_icon="📊", layout="wide")

st.markdown(
    "\n<style>\n:root { color-scheme: dark; }\nhtml, body, [data-testid=\"stAppViewContainer\"], .stApp,\n[data-testid=\"stMain\"], [data-testid=\"stHeader\"] {\n  background: #07111f !important; color: #e8f0fb !important;\n}\n.stApp { background: radial-gradient(ellipse at 12% 0%, #132746 0%, #091525 38%, #050c16 100%) !important; }\n.block-container { padding-top: 1.15rem !important; padding-bottom: 2rem !important; max-width: 1650px; }\nh1, h2, h3, h4, p, label, li, [data-testid=\"stMarkdownContainer\"] { color: #e8f0fb !important; }\nh1 { font-weight: 800 !important; letter-spacing: .025em; }\nh2, h3 { font-weight: 720 !important; }\n[data-testid=\"stCaptionContainer\"], .stCaption, small { color: #9fb2ca !important; }\n[data-testid=\"stSidebar\"] { background: #081426 !important; border-right: 1px solid #263e5a; }\n[data-testid=\"stMetric\"] {\n  background: rgba(18, 37, 61, .92) !important;\n  border: 1px solid #2b4562 !important;\n  border-radius: 11px !important;\n  padding: 12px !important;\n}\n[data-testid=\"stMetricLabel\"] *, [data-testid=\"stMetricValue\"] *, [data-testid=\"stMetricDelta\"] * { color: #edf4ff !important; }\n[data-testid=\"stTabs\"] button { color: #b6c8dd !important; font-weight: 700 !important; }\n[data-testid=\"stTabs\"] button[aria-selected=\"true\"] { color: #5fc7ff !important; border-bottom-color: #28a9ee !important; }\n[data-testid=\"stSelectbox\"] div[data-baseweb=\"select\"] > div,\n[data-testid=\"stMultiSelect\"] div[data-baseweb=\"select\"] > div,\n[data-testid=\"stTextInput\"] input, [data-testid=\"stNumberInput\"] input,\n[data-testid=\"stDateInput\"] input, [data-testid=\"stTextArea\"] textarea {\n  background: #12243a !important; border-color: #38516e !important; color: #f0f6ff !important;\n}\n[data-testid=\"stDataFrame\"], [data-testid=\"stTable\"] {\n  background: rgba(11, 25, 43, .86) !important; border: 1px solid #2b4563 !important; border-radius: 9px !important;\n}\n[data-testid=\"stExpander\"] {\n  background: rgba(13, 29, 49, .72) !important; border: 1px solid #2b4563 !important; border-radius: 10px !important;\n}\n[data-testid=\"stAlert\"] { background: rgba(18, 38, 63, .95) !important; border: 1px solid #385373 !important; }\n[data-testid=\"stAlert\"] p { color: #e1edfc !important; }\nhr { border-color: #2a405b !important; }\na { color: #69c8ff !important; }\nbutton[kind=\"primary\"] { background: #075bd8 !important; border-color: #1687ff !important; }\n\n/* Dark, readable widget and table palette */\n[data-testid=\"stSelectbox\"] [data-baseweb=\"select\"],\n[data-testid=\"stMultiSelect\"] [data-baseweb=\"select\"],\n[data-testid=\"stTextInput\"] input,\n[data-testid=\"stNumberInput\"] input,\n[data-testid=\"stDateInput\"] input,\n[data-testid=\"stTimeInput\"] input,\n[data-testid=\"stTextArea\"] textarea,\n[data-testid=\"stTextArea\"] [contenteditable=\"true\"] {\n  background-color:#12243a !important; color:#f0f6ff !important;\n  -webkit-text-fill-color:#f0f6ff !important; border-color:#45617f !important;\n}\n[data-testid=\"stSelectbox\"] [data-baseweb=\"select\"] *,\n[data-testid=\"stMultiSelect\"] [data-baseweb=\"select\"] *,\n[data-testid=\"stTextInput\"] input, [data-testid=\"stNumberInput\"] input,\n[data-testid=\"stDateInput\"] input, [data-testid=\"stTimeInput\"] input,\n[data-testid=\"stTextArea\"] textarea {\n  color:#f0f6ff !important; -webkit-text-fill-color:#f0f6ff !important;\n}\n[data-testid=\"stCheckbox\"] label, [data-testid=\"stRadio\"] label,\n[data-testid=\"stToggle\"] label, [data-testid=\"stSelectbox\"] label,\n[data-testid=\"stMultiSelect\"] label, [data-testid=\"stTextInput\"] label,\n[data-testid=\"stNumberInput\"] label, [data-testid=\"stDateInput\"] label,\n[data-testid=\"stTimeInput\"] label, [data-testid=\"stTextArea\"] label { color:#dce8f7 !important; }\n[data-testid=\"stDataFrame\"], [data-testid=\"stTable\"], [data-testid=\"stDataEditor\"],\n[data-testid=\"stTable\"] table, [data-testid=\"stDataFrame\"] > div {\n  background-color:#0b192b !important; color:#e8f0fb !important; border-color:#2b4563 !important;\n}\n[data-testid=\"stTable\"] thead tr, [data-testid=\"stTable\"] thead th {\n  background-color:#18314d !important; color:#f0f6ff !important;\n}\n[data-testid=\"stTable\"] tbody tr, [data-testid=\"stTable\"] tbody td {\n  background-color:#10243a !important; color:#e8f0fb !important; border-color:#294560 !important;\n}\n[data-testid=\"stExpander\"] details, [data-testid=\"stExpander\"] summary {\n  background-color:rgba(13,29,49,.9) !important; color:#e8f0fb !important;\n}\ndiv[data-baseweb=\"popover\"], div[data-baseweb=\"popover\"] > div,\nul[role=\"listbox\"], [role=\"listbox\"] { background-color:#12243a !important; color:#f0f6ff !important; border-color:#45617f !important; }\nli[role=\"option\"], div[role=\"option\"] { background-color:#12243a !important; color:#f0f6ff !important; -webkit-text-fill-color:#f0f6ff !important; }\nli[role=\"option\"]:hover, div[role=\"option\"]:hover,\nli[role=\"option\"][aria-selected=\"true\"], div[role=\"option\"][aria-selected=\"true\"],\nli[role=\"option\"][data-highlighted=\"true\"], div[role=\"option\"][data-highlighted=\"true\"] {\n  background-color:#234568 !important; color:#ffffff !important; -webkit-text-fill-color:#ffffff !important;\n}\ndiv[data-baseweb=\"popover\"], div[data-baseweb=\"popover\"] > div, ul[role=\"listbox\"] {\n  background: #12243a !important; border: 1px solid #38516e !important;\n}\nli[role=\"option\"], div[role=\"option\"] { background: #12243a !important; color: #f0f6ff !important; }\nli[role=\"option\"]:hover, div[role=\"option\"]:hover,\nli[role=\"option\"][data-highlighted=\"true\"], div[role=\"option\"][data-highlighted=\"true\"] {\n  background: #234568 !important; color: #fff !important;\n}\n</style>\n",
    unsafe_allow_html=True,
)
st.sidebar.markdown("## SYSTEM CONTROL")
st.sidebar.markdown("**Mode:** PAPER")
st.sidebar.markdown("**Market data:** READ ONLY")
st.sidebar.markdown("**Broker order placement:** DISABLED")
st.sidebar.caption("Signal research and paper tracking only. Manual execution remains separate.")
st.sidebar.divider()
st.sidebar.markdown("### ANGEL ONE SHARED FEED · READ ONLY")

_equity_feed_status = read_equity_feed_status()
_equity_feed_heartbeat = feed_heartbeat_is_active(_equity_feed_status)
_equity_feed_process = st.session_state.get("equity_feed_process")
_equity_feed_owned_running = (
    _equity_feed_process is not None and _equity_feed_process.poll() is None
)
_equity_feed_running = _equity_feed_heartbeat or _equity_feed_owned_running
_equity_now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
_equity_feed_window_closed = _equity_now_ist.time() >= clock_time(15, 40)

if _equity_feed_window_closed:
    st.sidebar.info(
        "NSE cash-market hours have ended. The WebSocket may wait without fresh ticks; "
        "use the After-Hours Equity Radar below for completed-daily-candle analysis."
    )

if st.sidebar.button(
    "CONNECT ANGEL ONE · READ ONLY",
    type="primary",
    width="stretch",
    disabled=_equity_feed_running,
):
    try:
        if not LIVE_RUNNER.exists():
            raise FileNotFoundError(f"Feed runner not found: {LIVE_RUNNER}")
        flags = 0
        if sys.platform == "win32":
            flags = (
                getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        _started = subprocess.Popen(
            [sys.executable, str(LIVE_RUNNER)],
            cwd=str(APP_DIR),
            creationflags=flags,
        )
        st.session_state["equity_feed_process"] = _started
        st.sidebar.success(
            f"Read-only feed console opened (PID {_started.pid}). "
            "Keep that console open during the market session."
        )
    except Exception as exc:
        st.sidebar.error(f"Could not start Angel One feed: {type(exc).__name__}: {exc}")

if _equity_feed_running:
    if _equity_feed_heartbeat:
        _conn = str(_equity_feed_status.get("connection", "UNKNOWN")).upper()
        _health = str(_equity_feed_status.get("status", "UNKNOWN")).upper()
        st.sidebar.success(f"FEED RUNNER ACTIVE · {_conn} / {_health}")
    else:
        st.sidebar.info("FEED PROCESS STARTED · WAITING FOR FIRST STATUS UPDATE")
    if _equity_feed_owned_running:
        if st.sidebar.button("DISCONNECT FEED", width="stretch"):
            try:
                if sys.platform == "win32":
                    _equity_feed_process.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    _equity_feed_process.send_signal(signal.SIGINT)
                st.sidebar.info("Stop request sent. The feed will save its final status and exit.")
            except Exception as exc:
                st.sidebar.error(f"Could not send stop request: {type(exc).__name__}: {exc}")
    else:
        st.sidebar.caption(
            "This feed was started outside this dashboard. Stop it with Ctrl+C in its PowerShell window."
        )
else:
    st.sidebar.warning("FEED RUNNER NOT ACTIVE · Connect to start market data.")

st.sidebar.divider()
st.sidebar.markdown("### m.Stock Type A · READ ONLY")
try:
    _mstock_feed_status = (
        json.loads(MSTOCK_STATUS_FILE.read_text(encoding="utf-8"))
        if MSTOCK_STATUS_FILE.is_file() else {}
    )
except (OSError, json.JSONDecodeError):
    _mstock_feed_status = {}
_mstock_feed_heartbeat = feed_heartbeat_is_active(_mstock_feed_status)
_mstock_feed_process = st.session_state.get("mstock_feed_process")
_mstock_feed_owned_running = (
    _mstock_feed_process is not None and _mstock_feed_process.poll() is None
)
_mstock_feed_running = _mstock_feed_heartbeat or _mstock_feed_owned_running

if st.sidebar.button(
    "CONNECT m.STOCK · READ ONLY",
    type="secondary",
    width="stretch",
    disabled=_mstock_feed_running,
):
    try:
        if not MSTOCK_RUNNER.is_file():
            raise FileNotFoundError(f"m.Stock feed runner not found: {MSTOCK_RUNNER}")
        flags = 0
        if sys.platform == "win32":
            flags = (
                getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        _mstock_started = subprocess.Popen(
            [sys.executable, str(MSTOCK_RUNNER)],
            cwd=str(APP_DIR),
            creationflags=flags,
        )
        st.session_state["mstock_feed_process"] = _mstock_started
        st.sidebar.success(
            f"m.Stock read-only console opened (PID {_mstock_started.pid}). "
            "Enter SMS OTP in that console if TOTP is not configured."
        )
    except Exception as exc:
        st.sidebar.error(f"Could not start m.Stock feed: {type(exc).__name__}: {exc}")

if _mstock_feed_running:
    if _mstock_feed_heartbeat:
        _mstock_conn = str(_mstock_feed_status.get("connection", "UNKNOWN")).upper()
        st.sidebar.success(f"m.Stock FEED ACTIVE · {_mstock_conn}")
    else:
        st.sidebar.info("m.Stock process started · waiting for authentication/feed status")
    if _mstock_feed_owned_running:
        if st.sidebar.button("DISCONNECT m.STOCK FEED", width="stretch"):
            try:
                if sys.platform == "win32":
                    _mstock_feed_process.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    _mstock_feed_process.send_signal(signal.SIGINT)
                st.sidebar.info("m.Stock stop request sent.")
            except Exception as exc:
                st.sidebar.error(f"Could not stop m.Stock feed: {type(exc).__name__}: {exc}")
    else:
        st.sidebar.caption("This m.Stock feed was started outside this dashboard.")
else:
    st.sidebar.warning("m.Stock feed is not active.")

st.markdown(
    """
    <style>
    .control-centre-nav { display:flex; flex-wrap:wrap; gap:8px; margin:.25rem 0 1rem; padding:10px; border:1px solid #294560; border-radius:11px; background:rgba(8,20,38,.92); }
    .control-centre-nav a { display:inline-block; padding:8px 12px; border-radius:8px; border:1px solid #365474; background:#102640; color:#dcecff !important; text-decoration:none !important; font-size:.76rem; font-weight:800; }
    .control-centre-nav a:hover { background:#075bd8; border-color:#1687ff; color:#fff !important; }
    </style>
    <div class="control-centre-nav">
      <a href="http://127.0.0.1:8510/" target="_self">CONTROL CENTRE</a>
      <a href="http://127.0.0.1:8512/" target="_self">OPTIONS BUYING</a>
      <a href="http://127.0.0.1:8513/" target="_self">OPTIONS SELLING</a>
      <a href="http://127.0.0.1:8514/" target="_self">EQUITY SCANNER</a>
    </div>
    """,
    unsafe_allow_html=True,
)
st.title("📊 TRADING OS v12 — EQUITY RADAR")
st.subheader("High-Quality Swing Setups")
st.caption("PRE-BREAKOUT + FRESH BREAKOUT | Maximum 30 qualified stocks; no forced list")

# The live feed panel refreshes independently; the rest of the dashboard stays in place.
@st.fragment(run_every="5s")
def render_live_feed_panel() -> None:
    # Read-only Angel One feed health. The dashboard never logs in or places orders.
    LIVE_DIR = REPORT_DIR / "angelone_live"
    LIVE_STATUS_FILE = LIVE_DIR / "feed_status.json"
    with st.expander("ANGEL ONE LIVE FEED — 5-MINUTE NSE CANDLES", expanded=True):
        live_status = read_equity_feed_status()
        if not live_status:
            st.info("Live feed is not running. Start run_angelone_feed.py locally after configuring the ignored .env file.")
        else:
            connection = str(live_status.get("connection", "UNKNOWN")).upper()
            provider_status = str(live_status.get("equity_status", live_status.get("status", "UNKNOWN"))).upper()
            heartbeat_active = feed_heartbeat_is_active(live_status)
            a, b, c, d = st.columns(4)
            a.metric("Connection", connection)
            b.metric("Instruments with ticks", int(live_status.get("instruments_with_ticks", 0)))
            c.metric("Mapped NSE tokens", int(live_status.get("mapped_equity_instruments", live_status.get("mapped_instruments", 0))))
            d.metric("Ticks received", int(live_status.get("tick_count", 0)))
            st.caption(
                f"Provider {live_status.get('provider', 'UNKNOWN')} · "
                f"Feed {live_status.get('feed_type', 'UNKNOWN')} · "
                f"Updated {live_status.get('updated_at_ist', 'unknown')} · "
                f"Heartbeat {'CURRENT' if heartbeat_active else 'EXPIRED/STOPPED'} · "
                f"Last tick {live_status.get('last_tick_ist', 'not received')} · "
                f"Universe {live_status.get('universe_size', live_status.get('expected_instruments', 'unknown'))} "
                f"· Mapped {live_status.get('mapped_instruments', live_status.get('expected_instruments', 'unknown'))}"
            )
            if connection != "CONNECTED":
                st.warning(
                    f"Angel One feed is {connection}. Live scans must remain disabled until "
                    "the shared worker reconnects and fresh exchange ticks are received."
                )
            elif not heartbeat_active:
                st.warning(
                    "The last recorded socket state was CONNECTED, but its worker heartbeat has expired. "
                    "Treat the feed as stopped; cached ticks cannot drive live scans."
                )
            elif provider_status in {"WAITING_FOR_TICKS", "STALE"}:
                market_now = datetime.now(ZoneInfo("Asia/Kolkata"))
                regular_cash_hours = (
                    market_now.weekday() < 5
                    and clock_time(9, 15) <= market_now.time() <= clock_time(15, 30)
                )
                if regular_cash_hours:
                    st.warning(
                        "Angel One WebSocket is connected, but fresh ticks are not arriving. "
                        "Treat displayed prices as stale until tick freshness returns."
                    )
                else:
                    st.info(
                        "Angel One WebSocket is connected. No fresh ticks are currently arriving; "
                        "this is expected outside regular NSE cash-market hours or on exchange holidays. "
                        "The feed will remain connected and wait for data."
                    )
            elif provider_status != "RECEIVING":
                st.warning(f"Live feed health is {provider_status}. Stale or missing ticks are not valid scan inputs.")
            if live_status.get("error"):
                st.error(str(live_status["error"]))
            if int(live_status.get("unmapped_count", 0)):
                st.warning(
                    f"{live_status.get('unmapped_count')} universe symbols could not be mapped to NSE EQ tokens. "
                    "These symbols are excluded from the live feed."
                )
            session_date = str(live_status.get("session_date") or datetime.now().strftime("%Y-%m-%d"))
            candle_file = LIVE_DIR / f"{session_date}_5m.csv"
            if candle_file.exists():
                try:
                    live_candles = pd.read_csv(candle_file)
                except Exception as exc:
                    st.warning(f"Could not read live candle file: {exc}")
                else:
                    if not live_candles.empty:
                        st.dataframe(live_candles.sort_values("timestamp", ascending=False).head(20),
                                     width="stretch", hide_index=True)
                    else:
                        st.info("No 5-minute candles have been received for this session yet.")
    
            intraday_dir = LIVE_DIR / "intraday"
            summaries = sorted(intraday_dir.glob("*_summary.json"), key=lambda path: path.stat().st_mtime, reverse=True) if intraday_dir.exists() else []
            if summaries:
                latest_summary_path = summaries[0]
                try:
                    intraday_summary = json.loads(latest_summary_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    intraday_summary = {}
                if intraday_summary:
                    st.markdown("### Latest live intraday scan")
                    x, y, z, w = st.columns(4)
                    x.metric("Scan", intraday_summary.get("scan_mode", "UNKNOWN"))
                    y.metric("Status", intraday_summary.get("scan_status", "UNKNOWN"))
                    z.metric("Candidates", int(intraday_summary.get("candidate_count", 0)))
                    w.metric("Live coverage", f"{float(intraday_summary.get('coverage_pct', 0)):.1f}%")
                    candidates_path = latest_summary_path.with_name(
                        latest_summary_path.name.replace("_summary.json", "_candidates.csv")
                    )
                    scan_status = str(intraday_summary.get("scan_status", "UNKNOWN")).upper()
                    candidate_count = int(intraday_summary.get("candidate_count", 0) or 0)
                    if scan_status == "COMPLETE" and candidate_count == 0:
                        # Empty CSVs are intentionally written as a two-byte newline
                        # when no candidates qualify. Do not parse them as a table.
                        st.info("No qualifying intraday candidates met the rules. No-trade is valid.")
                    elif candidate_count > 0:
                        if not candidates_path.exists():
                            st.warning(
                                f"Scan reports {candidate_count} candidates, but the candidates CSV is missing. "
                                "The shortlist is suppressed."
                            )
                        else:
                            try:
                                intraday_candidates = pd.read_csv(candidates_path)
                            except pd.errors.EmptyDataError:
                                st.warning(
                                    "Scan reports candidates, but the candidates CSV is empty. "
                                    "The shortlist is suppressed pending data repair."
                                )
                            except Exception as exc:
                                st.warning(f"Could not read intraday scan candidates: {exc}")
                            else:
                                if not intraday_candidates.empty:
                                    st.dataframe(intraday_candidates, width="stretch", hide_index=True)
                                else:
                                    st.warning(
                                        f"Scan reports {candidate_count} candidates, but the CSV has no rows. "
                                        "The shortlist is suppressed."
                                    )
                    if intraday_summary.get("scan_status") != "COMPLETE":
                        st.warning(
                            f"Intraday shortlist suppressed: {intraday_summary.get('block_reason', 'feed coverage or data quality gate failed')}."
                        )
            st.caption("Prices are built from Angel One SmartAPI Snap Quote ticks. Volume is reconstructed from cumulative day-volume changes; first observations after the opening bucket are marked partial. No order functions are used.")
    


render_live_feed_panel()


@st.fragment(run_every="5s")
def render_mstock_feed_panel() -> None:
    status_file = Path.home() / ".trading_intelligence" / "mstock_shared" / "feed_status.json"
    with st.expander("m.STOCK TYPE A — SECOND MARKET-DATA PROVIDER", expanded=False):
        try:
            status = json.loads(status_file.read_text(encoding="utf-8")) if status_file.is_file() else {}
        except (OSError, json.JSONDecodeError):
            status = {}
        if not status:
            st.info("m.Stock Type A feed has not been started. Configure local credentials, then use CONNECT m.STOCK in the sidebar.")
        else:
            connection = str(status.get("connection", "UNKNOWN")).upper()
            a, b, c, d = st.columns(4)
            a.metric("Connection", connection)
            b.metric("Mapped equities", int(status.get("mapped_equity_instruments", 0)))
            c.metric("Instruments with ticks", int(status.get("instruments_with_ticks", 0)))
            d.metric("Ticks received", int(status.get("tick_count", 0)))
            st.caption(
                f"Provider {status.get('provider', 'MSTOCK_TYPEA')} · "
                f"Feed {status.get('feed_type', 'UNKNOWN')} · "
                f"Updated {status.get('updated_at_ist', 'unknown')} · "
                f"Last tick {status.get('last_tick_ist', 'not received')} · "
                f"Universe {status.get('universe_size', 'unknown')} · "
                f"Unmapped {status.get('unmapped_count', 0)}"
            )
            if status.get("error"):
                st.warning(str(status["error"]))
            st.caption(
                "Independent m.Stock data store. It is not merged with Angel One ticks or used as a scan input "
                "until provider selection validates matching symbols, timestamps and freshness."
            )


render_mstock_feed_panel()


@st.fragment(run_every="5s")
def render_after_hours_radar_panel() -> None:
    with st.expander("AFTER-HOURS EQUITY RADAR — ANGEL ONE DAILY HISTORY", expanded=True):
        eod_status = read_eod_status()
        eod_process = st.session_state.get("eod_radar_process")
        process_running = eod_process is not None and eod_process.poll() is None
        status_running = eod_heartbeat_is_active(eod_status)
        running = process_running or status_running
        state = str(eod_status.get("state", "NOT_RUN")).upper()
        if state == "RUNNING" and not running:
            # A stale heartbeat with no owned worker is an interrupted run,
            # not a live scan. Keep the saved status for diagnostics and allow
            # a safe restart; the history client will reuse completed caches.
            state = "INTERRUPTED"
        phase = str(eod_status.get("phase", "READY")).replace("_", " ").title()

        st.caption(
            "Read-only Angel One Historical REST candles · latest completed daily session · "
            "cached locally · no second WebSocket · no broker order placement. "
            "Review splits/bonuses before relying on long-lookback technical levels; corporate-action "
            "adjustment metadata is not part of the documented OHLCV candle response."
        )

        if eod_status:
            total = int(eod_status.get("total", eod_status.get("mapped_equities", 0)) or 0)
            processed = int(eod_status.get("processed", 0) or 0)
            valid = int(eod_status.get("valid", eod_status.get("valid_data_count", 0)) or 0)
            cache_hits = int(eod_status.get("cache_hits", 0) or 0)
            api_requests = int(eod_status.get("api_requests", eod_status.get("historical_api_requests", 0)) or 0)
            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("Run status", state)
            c2.metric("History processed", f"{processed}/{total}" if total else "—")
            c3.metric("Valid histories", valid)
            c4.metric("Cache hits", cache_hits)
            c5.metric("Historical API calls", api_requests)
            if total:
                st.progress(min(1.0, processed / total))
            st.caption(
                f"Phase: {phase} · Current stock: {eod_status.get('current_symbol') or '—'} · "
                f"Data date: {eod_status.get('data_as_of', eod_status.get('data_cutoff_date', 'not available'))} · "
                f"Updated: {eod_status.get('updated_at_ist', 'unknown')}"
            )

            if state == "INTERRUPTED":
                st.warning(
                    "The previous radar run stopped updating and no active worker was found. "
                    "Its completed daily histories remain cached; start the radar again to resume "
                    "without re-downloading histories that are already current."
                )
            elif state == "FAILED":
                st.error(f"After-hours radar failed: {eod_status.get('error', 'See the runner console for details.')}")
            elif state == "INCOMPLETE":
                st.warning(
                    "No shortlist was published because no usable stock histories "
                    "were available or the benchmark could not be validated."
                )
            elif state in {"COMPLETE", "PARTIAL"}:
                if state == "PARTIAL":
                    st.warning(
                        f"PARTIAL COVERAGE ({eod_status.get('coverage_pct', 0)}%). "
                        f"Published {int(eod_status.get('qualified_count', 0) or 0)} "
                        f"qualified stocks from {valid} valid histories. "
                        f"{int(eod_status.get('missing_data_count', eod_status.get('unavailable', 0)) or 0)} "
                        "unavailable stocks were excluded; this is not a complete-universe scan."
                    )
                    st.caption(
                        f"Insufficient history: {int(eod_status.get('insufficient_history_count', 0) or 0)} · "
                        f"Invalid/stale: {int(eod_status.get('invalid_or_stale_history_count', 0) or 0)} · "
                        f"Unmapped: {int(eod_status.get('unmapped_equities', 0) or 0)}"
                    )
                    missing_core = eod_status.get("core_nifty100_missing", [])
                    if missing_core:
                        st.warning(
                            "NIFTY 100 core coverage is incomplete. Missing: "
                            + ", ".join(str(symbol) for symbol in missing_core)
                        )
                else:
                    st.success(
                        f"Completed using Angel One daily history through "
                        f"{eod_status.get('data_as_of', 'the last available session')}. "
                        f"Qualified stocks: {int(eod_status.get('qualified_count', 0) or 0)}."
                    )
                result_path = REPORT_DIR / "swing_scan.csv"
                if result_path.is_file():
                    try:
                        eod_results = pd.read_csv(result_path)
                    except Exception as exc:
                        st.warning(f"Could not read the completed radar results: {exc}")
                    else:
                        if not eod_results.empty:
                            display_columns = [
                                "rank", "symbol", "setup", "score", "price", "breakout_pct",
                                "rsi", "rvol", "entry", "stop_loss", "target_1", "target_2",
                                "target_3", "target_4",
                            ]
                            st.dataframe(
                                eod_results[[column for column in display_columns if column in eod_results.columns]],
                                width="stretch",
                                hide_index=True,
                            )
                        else:
                            st.info("No stocks met the strict swing-radar filters. No-trade is valid.")
            elif state == "RUNNING":
                st.info("Historical scan is running. This does not depend on live market ticks.")

        if not running:
            if not EOD_RUNNER.is_file():
                st.error("After-hours radar runner is missing. Update Trading OS to the feature branch before using this control.")
            elif st.button("RUN AFTER-HOURS EQUITY RADAR · READ ONLY", type="primary", key="run_after_hours_radar"):
                try:
                    flags = 0
                    if sys.platform == "win32":
                        flags = (
                            getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
                            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                        )
                    started = subprocess.Popen(
                        [sys.executable, str(EOD_RUNNER)],
                        cwd=str(APP_DIR),
                        creationflags=flags,
                    )
                    st.session_state["eod_radar_process"] = started
                    st.success(
                        f"After-hours historical scan started in its own console (PID {started.pid})."
                    )
                except Exception as exc:
                    st.error(f"Could not start the after-hours radar: {type(exc).__name__}: {exc}")
        else:
            st.info("One after-hours radar run is already active. Do not start another run.")


render_after_hours_radar_panel()


def render_market_positioning_panel() -> None:
    """Display read-only five-factor positioning context; never emits trade orders."""
    shared_dir = Path.home() / ".trading_intelligence" / "angelone_shared"
    institutional_dir = shared_dir / "institutional"
    institutional_file = institutional_dir / "latest.json"

    with st.expander("MARKET POSITIONING & CONFIRMATION", expanded=True):
        st.caption(
            "Price/volume · India VIX risk regime · index-futures price/OI · "
            "manual options-chain OI · NSE FII/DII and participant positioning. "
            "Research confirmation only; no automatic trade trigger."
        )
        selected_index = st.selectbox(
            "Index for positioning view",
            options=["NIFTY", "BANKNIFTY", "SENSEX"],
            key="positioning_underlying",
        )
        refresh_column, note_column = st.columns([1, 2.8])
        with refresh_column:
            refresh_institutions = st.button(
                "REFRESH NSE FII/DII DATA",
                key="refresh_nse_institutional_data",
            )
        with note_column:
            st.caption(
                "Manual, read-only refresh. NSE cash figures are provisional; "
                "participant-wise derivatives OI is an end-of-day report."
            )
        if refresh_institutions:
            try:
                with st.spinner("Fetching official NSE institutional reports..."):
                    fresh = fetch_institutional_data()
                st.success(
                    f"NSE cash flows updated for {fresh.get('cash_date')}; "
                    f"participant OI date: {(fresh.get('participant_oi') or {}).get('date', 'unavailable')}."
                )
            except Exception as exc:
                st.warning(
                    f"NSE institutional refresh failed ({type(exc).__name__}: {str(exc)[:180]}). "
                    "Previously cached reports, if any, remain available."
                )

        try:
            snapshot = build_live_market_positioning(
                selected_index,
                shared_dir=shared_dir,
                institutional_file=institutional_file,
            )
        except Exception as exc:
            st.error(f"Market positioning could not be calculated safely: {type(exc).__name__}: {exc}")
            return

        confluence = snapshot["confluence"]
        status = confluence["status"]
        if status == "BULLISH CONFIRMATION":
            st.success(status)
        elif status == "BEARISH CONFIRMATION":
            st.error(status)
        elif status == "MIXED EVIDENCE":
            st.warning(status)
        else:
            st.info(status)

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric(
            "Price / Volume",
            snapshot["price_trend"],
            f"{snapshot['price_change_pct']:+.2f}%" if snapshot["price_change_pct"] is not None else "Change unavailable",
        )
        c2.metric(
            "India VIX",
            f"{snapshot['vix_level']:.2f}" if snapshot["vix_level"] is not None else "—",
            snapshot["vix_regime"],
        )
        futures = snapshot["futures"]
        c3.metric(
            "Index Futures",
            futures["label"],
            f"ΔOI {futures['oi_change']:+,}" if futures["oi_change"] is not None else "OI baseline unavailable",
        )
        options = snapshot["options"]
        c4.metric(
            "Options PCR",
            f"{options['pcr']:.2f}" if options.get("pcr") is not None else "—",
            options.get("oi_bias", "INSUFFICIENT DATA"),
        )
        c5.metric("FII/DII Context", snapshot["institutional_bias"])

        evidence = [
            {"Evidence group": "Price trend and volume",
             "Reading": snapshot["price_trend"],
             "Detail": (
                 f"Day change {snapshot['price_change_pct']:+.2f}% · "
                 f"front-month futures volume {snapshot['price_volume']:,.0f} · "
                 f"tick age {snapshot['price_tick_age_seconds']}s"
                 if snapshot["price_change_pct"] is not None and snapshot["price_volume"] is not None
                 else "Fresh spot tick and day volume are required"
             )},
            {"Evidence group": "India VIX",
             "Reading": snapshot["vix_regime"],
             "Detail": (
                 f"Level {snapshot['vix_level']:.2f} · tick age {snapshot['vix_tick_age_seconds']}s"
                 if snapshot["vix_level"] is not None else "Fresh India VIX tick required"
             )},
            {"Evidence group": "Index futures price / OI",
             "Reading": futures["label"],
             "Detail": (
                 f"Price change {futures['price_change_pct']:+.3f}% · "
                 f"OI change {futures['oi_change']:+,} ({futures['oi_change_pct']:+.3f}%)"
                 if futures["oi_change"] is not None and futures["oi_change_pct"] is not None
                 else "Two same-contract five-minute observations are required"
             )},
            {"Evidence group": "Options-chain OI / PCR",
             "Reading": options.get("oi_bias", "INSUFFICIENT DATA"),
             "Detail": (
                 f"Source {options.get('source', '—')} · expiry {options.get('expiry', '—')} · "
                 f"PCR {options.get('pcr') if options.get('pcr') is not None else '—'} · "
                 f"snapshot age {options.get('age_seconds', '—')}s"
             )},
            {"Evidence group": "FII/DII cash and derivatives",
             "Reading": snapshot["institutional_bias"],
             "Detail": (
                 f"Cash report {snapshot.get('institutional_cash_date') or 'unavailable'} · "
                 f"participant OI {snapshot.get('participant_oi_date') or 'unavailable'}"
             )},
        ]
        st.dataframe(pd.DataFrame(evidence), width="stretch", hide_index=True)

        if institutional_file.is_file():
            try:
                institutional_snapshot = json.loads(
                    institutional_file.read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                institutional_snapshot = {}
            cash_rows = [
                {
                    "Institution": name,
                    "Buy (₹ Cr)": values.get("buy_value_cr"),
                    "Sell (₹ Cr)": values.get("sell_value_cr"),
                    "Net (₹ Cr)": values.get("net_value_cr"),
                    "Report Date": values.get("date"),
                    "Status": "PROVISIONAL" if values.get("provisional") else "FINAL / UNKNOWN",
                }
                for name, values in (institutional_snapshot.get("cash") or {}).items()
                if name in {"FII/FPI", "DII"}
            ]
            if cash_rows:
                st.markdown("**Latest FII/FPI and DII cash activity**")
                st.dataframe(pd.DataFrame(cash_rows), width="stretch", hide_index=True)

            participant_data = institutional_snapshot.get("participant_oi") or {}
            participant_rows = []
            for name, values in (participant_data.get("participants") or {}).items():
                changes = (institutional_snapshot.get("participant_oi_changes") or {}).get(name, {})
                participant_rows.append({
                    "Participant": name,
                    "Index Futures Long": values.get("index_futures_long"),
                    "Index Futures Short": values.get("index_futures_short"),
                    "Net Futures OI": values.get("index_futures_net"),
                    "Net Futures OI Change": changes.get("index_futures_net_change"),
                    "Index Calls Long": values.get("index_call_long"),
                    "Index Calls Short": values.get("index_call_short"),
                    "Index Puts Long": values.get("index_put_long"),
                    "Index Puts Short": values.get("index_put_short"),
                    "Report Date": participant_data.get("date"),
                })
            if participant_rows:
                st.markdown("**Participant-wise index-futures positioning**")
                st.dataframe(pd.DataFrame(participant_rows), width="stretch", hide_index=True)

        history_path = institutional_dir / "cash_history.csv"
        if history_path.is_file():
            try:
                cash_history = pd.read_csv(history_path)
                if not cash_history.empty and {"date", "category", "net_value_cr"}.issubset(cash_history.columns):
                    cash_history["date"] = pd.to_datetime(cash_history["date"], errors="coerce")
                    cash_history["net_value_cr"] = pd.to_numeric(cash_history["net_value_cr"], errors="coerce")
                    cash_history = cash_history.dropna(subset=["date", "net_value_cr"]).sort_values("date")
                    window_rows = []
                    for category in ("FII/FPI", "DII"):
                        category_rows = cash_history[cash_history["category"].astype(str).str.upper() == category.upper()]
                        values = []
                        for days in (1, 5, 20):
                            last = category_rows.drop_duplicates("date", keep="last").tail(days)
                            values.append(last["net_value_cr"].sum() if not last.empty else None)
                        window_rows.append({
                            "Institution": category,
                            "Latest 1 day (₹ Cr)": values[0],
                            "Last 5 sessions (₹ Cr)": values[1],
                            "Last 20 sessions (₹ Cr)": values[2],
                        })
                    st.markdown("**Institutional cash-flow history (₹ crore)**")
                    st.dataframe(pd.DataFrame(window_rows), width="stretch", hide_index=True)
            except Exception as exc:
                st.caption(f"Institutional cash-flow history is not available: {type(exc).__name__}")

        if confluence["missing"]:
            st.caption("Insufficient evidence: " + ", ".join(confluence["missing"]))
        st.caption(
            f"Generated {snapshot['generated_at_utc']} · "
            "VIX is a volatility/risk filter, not a directional vote. "
            "Option premium/OI combinations are possible positioning clues, not proof of writing. "
            "Stale, missing or first-baseline data is not converted into a signal."
        )


render_market_positioning_panel()
st.divider()
with st.expander("STOCK MOMENTUM ENGINE — EVENT & ANOMALY WATCH", expanded=True):
    engine_summary_path = REPORT_DIR / "stock_engine_summary.json"
    engine_alerts_path = REPORT_DIR / "stock_engine_alerts.csv"
    try:
        engine_summary = json.loads(engine_summary_path.read_text(encoding="utf-8")) if engine_summary_path.exists() else {}
    except (OSError, json.JSONDecodeError):
        engine_summary = {}
    if not engine_summary:
        st.info("Stock Engine event reports will appear after the next successful pre-close radar run.")
    else:
        status = str(engine_summary.get("scan_status", "UNKNOWN")).upper()
        coverage = float(engine_summary.get("coverage_pct", 0) or 0)
        a, b, c, d = st.columns(4)
        a.metric("Scan status", status)
        b.metric("Nifty Total Market universe", int(engine_summary.get("stocks_in_universe", 0)))
        c.metric("Valid histories", int(engine_summary.get("valid_data_count", 0)))
        d.metric("Market-event alerts", int(engine_summary.get("anomaly_count", 0)))
        st.caption(
            f"Generated {engine_summary.get('generated_at_ist', 'time unavailable')} · "
            f"Coverage {coverage:.1f}% · Benchmark {engine_summary.get('benchmark_status', 'UNKNOWN')}"
        )
        if status == "PARTIAL":
            st.warning(
                "PARTIAL COVERAGE: event alerts use only valid histories. "
                "Unavailable stocks were excluded; this is not a complete-universe scan."
            )
        elif status != "COMPLETE":
            st.warning("The stock scan is incomplete. Treat event coverage as unavailable.")
        if engine_alerts_path.exists():
            try:
                anomaly_frame = pd.read_csv(engine_alerts_path)
            except Exception as exc:
                st.warning(f"Could not read stock event alerts: {exc}")
            else:
                if anomaly_frame.empty:
                    st.info("No market-event or anomaly alerts passed the engine filters.")
                else:
                    severity_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "WARNING": 3}
                    anomaly_frame["severity_rank"] = anomaly_frame["severity"].map(severity_order).fillna(9)
                    anomaly_frame = anomaly_frame.sort_values(
                        ["severity_rank", "daily_change_pct"],
                        ascending=[True, False],
                    )
                    columns = [
                        "symbol", "severity", "headline", "daily_change_pct",
                        "gap_pct", "volume_ratio", "average_turnover_inr",
                        "data_date", "data_status", "note",
                    ]
                    st.dataframe(
                        anomaly_frame[[column for column in columns if column in anomaly_frame.columns]].head(50),
                        width="stretch",
                        hide_index=True,
                    )
        st.caption(
            "5–10% moves are momentum events; 10%+ upside and possible sweep patterns are watch-only. "
            "A liquidity-sweep label is an OHLCV pattern, not proof of manipulation. "
            f"Data source: {engine_summary.get('data_provider', 'YFINANCE_DAILY')} · "
            f"daily history through {engine_summary.get('data_as_of', 'latest available report')}. "
            "Historical analysis is not a live quote."
        )


def load_summary():
    try:
        return json.loads(SUMMARY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def normalize_columns(frame):
    """Accept current lowercase CSV headers and older mixed-case headers."""
    frame = frame.copy()
    frame.columns = [str(column).strip().lower() for column in frame.columns]
    frame = frame.loc[:, ~frame.columns.duplicated(keep="first")].copy()
    aliases = {
        "symbol": ("symbol", "ticker"),
        "setup": ("setup", "setup_type"),
        "score": ("score", "total_score"),
        "price": ("price", "close"),
        "breakout_pct": ("breakout_pct", "breakoutdistance_pct"),
        "rsi": ("rsi",),
        "rvol": ("rvol", "relative_volume"),
        "entry": ("entry", "entry_price"),
        "stop_loss": ("stop_loss", "sl", "stop"),
        "target_1": ("target_1", "t1"),
        "target_2": ("target_2", "t2"),
        "target_3": ("target_3", "t3"),
        "target_4": ("target_4", "t4"),
        "rs20": ("rs20",),
        "rs60": ("rs60",),
        "stockrs": ("stockrs", "stock_rs"),
        "base_range": ("base_range", "baserange"),
        "compression": ("compression",),
        "extension": ("extension",),
        "resistance": ("resistance",),
        "closing_strength": ("closing_strength", "closingstrength"),
        "risk_pct": ("risk_pct", "riskpct"),
        "rank": ("rank",),
    }
    for target, choices in aliases.items():
        if target not in frame.columns:
            source = next((name for name in choices if name in frame.columns), None)
            if source:
                frame[target] = frame[source]
    for col in ("symbol", "setup", "score"):
        if col not in frame.columns:
            frame[col] = "" if col != "score" else 0
    frame["symbol"] = frame["symbol"].fillna("").astype(str).str.strip().str.upper()
    frame["setup"] = (
        frame["setup"].fillna("").astype(str).str.strip().str.upper()
        .str.replace("_", "-", regex=False)
    )
    for col in frame.columns:
        if col not in ("symbol", "setup"):
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame[frame["symbol"].ne("") & frame["setup"].isin(["PRE-BREAKOUT", "FRESH BREAKOUT"])]
    frame = frame.sort_values("score", ascending=False).drop_duplicates("symbol").head(MAX_RESULTS)
    return frame.reset_index(drop=True)


summary = load_summary()
if not REPORT_FILE.exists():
    st.error("No scan report is available yet. Run the Trading OS v12 scanner first.")
    st.stop()

if not summary.get("generated_at"):
    st.warning(
        "The scan summary is missing its scan timestamp. The committed CSV may be an old report, "
        "so the dashboard is hiding it rather than presenting it as current. Run the Trading OS v12 "
        "workflow once to publish a fresh CSV, Markdown report, and summary."
    )
    st.stop()

try:
    df = normalize_columns(pd.read_csv(REPORT_FILE))
except Exception as exc:
    st.error(f"Could not read the latest scan report: {exc}")
    st.stop()

market = str(summary.get("market_sentiment", "UNKNOWN")).replace("_", " ").upper()
status = str(summary.get("status", "UNKNOWN")).upper()
generated_at = summary.get("generated_at")
if status == "PARTIAL":
    st.warning(
        f"PARTIAL COVERAGE: {summary.get('coverage', 'some stock histories unavailable')}. "
        "The shortlist below is ranked only from valid histories; excluded stocks are listed in data-coverage diagnostics."
    )
elif status == "INCOMPLETE":
    st.warning("The latest scan is incomplete. Do not interpret an empty shortlist as a market signal.")
if generated_at:
    try:
        stamp = pd.to_datetime(generated_at, utc=True).tz_convert("Asia/Kolkata")
        source = summary.get("data_provider", "YFINANCE_DAILY")
        data_date = summary.get("data_as_of", "not recorded")
        st.caption(
            f"Market regime: {market} | Scan status: {status} | Generated: {stamp:%d %b %Y, %I:%M %p IST} | "
            f"Source: {source} | Data date: {data_date}"
        )
    except (TypeError, ValueError):
        st.caption(f"Market regime: {market} | Scan status: {status}")
else:
    st.caption(f"Market regime: {market} | Scan status: {status} | Scan timestamp unavailable")

total = summary.get("stocks_in_universe", "—")
valid = summary.get("valid_data_count", "—")
raw = summary.get("raw_setup_count", "—")
a, b, c, d = st.columns(4)
a.metric("Stocks Scanned", total)
b.metric("Valid History", valid)
c.metric("Raw Setups", raw)
d.metric("Qualified Stocks", len(df))

pre = df[df["setup"].eq("PRE-BREAKOUT")]
fresh = df[df["setup"].eq("FRESH BREAKOUT")]

st.divider()
if df.empty:
    st.warning("NO HIGH-QUALITY SETUPS PASSED TODAY'S FILTER.")
    st.info("This is intentional. The scanner will not fill the shortlist with weak stocks.")
else:
    e, f, g = st.columns(3)
    e.metric("Pre-Breakout", len(pre))
    f.metric("Fresh Breakout", len(fresh))
    g.metric("Top Score", f"{df['score'].max():.0f}/100")

    st.header("🏆 Master Ranking")
    master_columns = [
        "rank", "symbol", "setup", "score", "price", "breakout_pct", "rsi", "rvol",
        "entry", "stop_loss", "target_1", "target_2", "target_3", "target_4",
    ]
    st.dataframe(df[[col for col in master_columns if col in df.columns]],
                 use_container_width=True, hide_index=True)

    st.divider()
    st.header("👀 PRE-BREAKOUT")
    if pre.empty:
        st.info("No candidates cleared for the PRE-BREAKOUT category.")
    else:
        cols = ["rank", "symbol", "score", "breakout_pct", "rsi", "rvol", "entry",
                "stop_loss", "target_1", "target_2", "target_3", "target_4"]
        st.dataframe(pre[[col for col in cols if col in pre.columns]],
                     use_container_width=True, hide_index=True)

    st.divider()
    st.header("🚀 FRESH BREAKOUT")
    if fresh.empty:
        st.info("No candidates cleared for the FRESH BREAKOUT category.")
    else:
        cols = ["rank", "symbol", "score", "breakout_pct", "rsi", "rvol", "entry",
                "stop_loss", "target_1", "target_2", "target_3", "target_4"]
        st.dataframe(fresh[[col for col in cols if col in fresh.columns]],
                     use_container_width=True, hide_index=True)

    st.divider()
    st.header("🔎 Stock Details")
    selected_symbol = st.selectbox("Select stock", df["symbol"].tolist())
    row = df[df["symbol"].eq(selected_symbol)].iloc[0]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Setup", row.get("setup", "—"))
    m2.metric("Score", f"{row.get('score', 0):.0f}/100")
    m3.metric("RSI", f"{row.get('rsi', float('nan')):.1f}" if pd.notna(row.get("rsi")) else "—")
    m4.metric("RVOL", f"{row.get('rvol', float('nan')):.2f}" if pd.notna(row.get("rvol")) else "—")

    technical_fields = [
        ("Breakout %", "breakout_pct"), ("RS20", "rs20"), ("RS60", "rs60"),
        ("Stock vs NIFTY", "stockrs"), ("Base Range", "base_range"),
        ("Compression", "compression"), ("Extension", "extension"),
        ("Resistance", "resistance"), ("Closing Strength", "closing_strength"),
    ]
    technical = [{"Metric": label, "Value": row[field]} for label, field in technical_fields
                 if field in row.index and pd.notna(row[field])]
    if technical:
        st.markdown("### Technical Structure")
        st.dataframe(pd.DataFrame(technical), use_container_width=True, hide_index=True)

    trade_fields = [
        ("Entry", "entry", "Entry"), ("Stop Loss", "stop_loss", "Risk Control"),
        ("T1", "target_1", "1R"), ("T2", "target_2", "2R"),
        ("T3", "target_3", "3R"), ("T4", "target_4", "4R"),
    ]
    trade_plan = [{"Level": label, "Price": row[field], "Risk Multiple": multiple}
                  for label, field, multiple in trade_fields
                  if field in row.index and pd.notna(row[field])]
    if trade_plan:
        st.markdown("### 🎯 Trade Plan")
        st.dataframe(pd.DataFrame(trade_plan), use_container_width=True, hide_index=True)
        st.caption("Targets: T1=1R | T2=2R | T3=3R | T4=4R. R = Entry − Stop Loss.")

st.divider()
st.caption("The scanner has a maximum shortlist of 30 stocks but never forces 30.")
st.caption("A scanner score is a ranking measure, not a prediction or guarantee.")


# Persistent trade-outcome log (updated after each complete scanner run).
TRACKER_FILE = REPORT_DIR / "trade_outcomes.csv"
st.divider()
st.header("📈 Trade Outcome Tracker")
st.caption(
    "Each qualified signal is tracked from its signal date. Target hits are recorded separately; "
    "a stop and target touched in the same daily candle are treated conservatively."
)
if TRACKER_FILE.exists():
    try:
        outcomes = pd.read_csv(TRACKER_FILE).fillna("")
    except Exception as exc:
        st.warning(f"Could not read the outcome tracker: {exc}")
    else:
        if outcomes.empty:
            st.info("No qualified signals have been recorded yet.")
        else:
            for col in ("status", "symbol", "setup"):
                if col in outcomes.columns:
                    outcomes[col] = outcomes[col].astype(str)
            status_series = outcomes.get("status", pd.Series("", index=outcomes.index)).str.upper()
            t1_series = outcomes.get("t1_hit_date", pd.Series("", index=outcomes.index)).astype(str).str.strip()
            t2_series = outcomes.get("t2_hit_date", pd.Series("", index=outcomes.index)).astype(str).str.strip()
            t3_series = outcomes.get("t3_hit_date", pd.Series("", index=outcomes.index)).astype(str).str.strip()
            t4_series = outcomes.get("t4_hit_date", pd.Series("", index=outcomes.index)).astype(str).str.strip()
            stop_series = outcomes.get("stop_hit_date", pd.Series("", index=outcomes.index)).astype(str).str.strip()
            active_count = int((~status_series.isin(["STOP_LOSS", "STOP_AFTER_TARGET", "TARGET_4", "TIMEOUT_20_SESSIONS"])).sum())
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Signals Logged", len(outcomes))
            m2.metric("Active", active_count)
            m3.metric("T1 Hit", int(t1_series.ne("").sum()))
            m4.metric("T2 Hit", int(t2_series.ne("").sum()))
            m5.metric("Stops Hit", int(stop_series.ne("").sum()))

            display_cols = [
                "signal_date", "symbol", "setup", "score", "entry", "stop_loss",
                "target_1", "target_2", "target_3", "target_4",
                "last_close", "sessions_tracked", "t1_hit_date", "t2_hit_date",
                "t3_hit_date", "t4_hit_date", "stop_hit_date", "first_event",
                "first_event_date", "status",
            ]
            available_cols = [col for col in display_cols if col in outcomes.columns]
            display_labels = {
                "signal_date": "Signal Date",
                "symbol": "Symbol",
                "setup": "Setup",
                "score": "Score",
                "entry": "Entry Price",
                "stop_loss": "Stop Loss",
                "target_1": "T1 Price",
                "target_2": "T2 Price",
                "target_3": "T3 Price",
                "target_4": "T4 Price",
                "last_close": "Last Close",
                "sessions_tracked": "Sessions",
                "t1_hit_date": "T1 Hit Date",
                "t2_hit_date": "T2 Hit Date",
                "t3_hit_date": "T3 Hit Date",
                "t4_hit_date": "T4 Hit Date",
                "stop_hit_date": "Stop Hit Date",
                "first_event": "First Event",
                "first_event_date": "First Event Date",
                "status": "Status",
            }
            st.dataframe(
                outcomes[available_cols].rename(columns=display_labels),
                use_container_width=True,
                hide_index=True,
            )
            st.caption(
                "T1–T4 columns show the first date each target was reached. "
                "ACTIVE records continue tracking up to 20 sessions, unless the stop or T4 is reached first. "
                "This is historical signal evaluation, not a guarantee of executable fills."
            )
else:
    st.info(
        "The tracker will appear after the next complete scanner run creates reports/trade_outcomes.csv."
    )
