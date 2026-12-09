"""Single-tab local control centre and navigation home for three independent engines."""
from __future__ import annotations

import json
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import streamlit as st

from market_structure.chart import build_market_structure_figure
from market_structure.consumer import read_market_map_status
from market_structure.live_chart import read_live_index_candles

ROOT = Path(__file__).resolve().parent
ANGELONE_STATUS_FILE = Path.home() / ".trading_intelligence" / "angelone_shared" / "feed_status.json"
MSTOCK_STATUS_FILE = Path.home() / ".trading_intelligence" / "mstock_shared" / "feed_status.json"
ANGELONE_RUNNER = ROOT / "run_angelone_feed.py"
MSTOCK_RUNNER = ROOT / "run_mstock_feed.py"
IST = ZoneInfo("Asia/Kolkata")
WORKSPACES = [
    {
        "name": "OPTIONS BUYING",
        "port": 8512,
        "url": "http://127.0.0.1:8512/",
        "detail": "Index options buying · independent strategy rules · buying paper book",
    },
    {
        "name": "VIX-ASSISTED OPTIONS SELLING",
        "port": 8513,
        "url": "http://127.0.0.1:8513/",
        "detail": "Defined-risk spreads on NIFTY 50, BANK NIFTY and SENSEX · India VIX is a volatility filter only",
    },
    {
        "name": "EQUITY SCANNER",
        "port": 8514,
        "url": "http://127.0.0.1:8514/",
        "detail": "Nifty Total Market · swing radar · 5-minute Angel One feed",
    },
]


def app_is_ready(port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1.5) as response:
            return response.status == 200
    except (OSError, URLError, TimeoutError):
        return False


def load_feed_status(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def feed_is_active(status: dict, max_age_seconds: int = 25) -> bool:
    """Only call a provider active while its status heartbeat is fresh."""
    stamp_text = status.get("updated_at_ist")
    if (
        not stamp_text
        or str(status.get("connection", "")).upper() != "CONNECTED"
        or str(status.get("status", "")).upper() != "RECEIVING"
    ):
        return False
    try:
        stamp = datetime.fromisoformat(str(stamp_text))
        if stamp.tzinfo is None:
            return False
        age = (datetime.now(stamp.tzinfo) - stamp).total_seconds()
        return -5 <= age <= max_age_seconds
    except (TypeError, ValueError, OverflowError):
        return False


def launch_feed(provider: str) -> subprocess.Popen:
    runner = ANGELONE_RUNNER if provider == "Angel One" else MSTOCK_RUNNER
    if not runner.is_file():
        raise FileNotFoundError(f"{provider} feed runner not found: {runner}")
    flags = 0
    if sys.platform == "win32":
        flags = (
            getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    return subprocess.Popen(
        [sys.executable, str(runner)],
        cwd=str(ROOT),
        creationflags=flags,
    )


def inject_theme() -> None:
    st.markdown(
        """
        <style>
        :root { color-scheme: dark; }
        html, body, [data-testid="stAppViewContainer"], .stApp,
        [data-testid="stMain"], [data-testid="stHeader"] {
            background:#07111f !important; color:#e8f0fb !important;
        }
        .stApp { background:radial-gradient(ellipse at 12% 0%,#132746 0%,#091525 38%,#050c16 100%) !important; }
        .block-container { max-width:1700px; padding-top:1rem; padding-bottom:2rem; }
        h1,h2,h3,h4,p,label,li,[data-testid="stMarkdownContainer"] { color:#e8f0fb !important; }
        [data-testid="stCaptionContainer"],small { color:#9fb2ca !important; }
        [data-testid="stSidebar"] { background:#081426 !important; border-right:1px solid #263e5a; }
        [data-testid="stMetric"] { background:rgba(18,37,61,.92) !important; border:1px solid #2b4562 !important; border-radius:11px !important; padding:12px !important; }
        [data-testid="stMetricLabel"] *,[data-testid="stMetricValue"] * { color:#edf4ff !important; }

/* Dark, readable widget and table palette */
[data-testid="stSelectbox"] [data-baseweb="select"],
[data-testid="stMultiSelect"] [data-baseweb="select"],
[data-testid="stTextInput"] input,
[data-testid="stNumberInput"] input,
[data-testid="stDateInput"] input,
[data-testid="stTimeInput"] input,
[data-testid="stTextArea"] textarea,
[data-testid="stTextArea"] [contenteditable="true"] {
  background-color:#12243a !important; color:#f0f6ff !important;
  -webkit-text-fill-color:#f0f6ff !important; border-color:#45617f !important;
}
[data-testid="stSelectbox"] [data-baseweb="select"] *,
[data-testid="stMultiSelect"] [data-baseweb="select"] *,
[data-testid="stTextInput"] input, [data-testid="stNumberInput"] input,
[data-testid="stDateInput"] input, [data-testid="stTimeInput"] input,
[data-testid="stTextArea"] textarea {
  color:#f0f6ff !important; -webkit-text-fill-color:#f0f6ff !important;
}
[data-testid="stCheckbox"] label, [data-testid="stRadio"] label,
[data-testid="stToggle"] label, [data-testid="stSelectbox"] label,
[data-testid="stMultiSelect"] label, [data-testid="stTextInput"] label,
[data-testid="stNumberInput"] label, [data-testid="stDateInput"] label,
[data-testid="stTimeInput"] label, [data-testid="stTextArea"] label { color:#dce8f7 !important; }
[data-testid="stDataFrame"], [data-testid="stTable"], [data-testid="stDataEditor"],
[data-testid="stTable"] table, [data-testid="stDataFrame"] > div {
  background-color:#0b192b !important; color:#e8f0fb !important; border-color:#2b4563 !important;
}
[data-testid="stTable"] thead tr, [data-testid="stTable"] thead th {
  background-color:#18314d !important; color:#f0f6ff !important;
}
[data-testid="stTable"] tbody tr, [data-testid="stTable"] tbody td {
  background-color:#10243a !important; color:#e8f0fb !important; border-color:#294560 !important;
}
[data-testid="stExpander"] details, [data-testid="stExpander"] summary {
  background-color:rgba(13,29,49,.9) !important; color:#e8f0fb !important;
}
div[data-baseweb="popover"], div[data-baseweb="popover"] > div,
ul[role="listbox"], [role="listbox"] { background-color:#12243a !important; color:#f0f6ff !important; border-color:#45617f !important; }
li[role="option"], div[role="option"] { background-color:#12243a !important; color:#f0f6ff !important; -webkit-text-fill-color:#f0f6ff !important; }
li[role="option"]:hover, div[role="option"]:hover,
li[role="option"][aria-selected="true"], div[role="option"][aria-selected="true"],
li[role="option"][data-highlighted="true"], div[role="option"][data-highlighted="true"] {
  background-color:#234568 !important; color:#ffffff !important; -webkit-text-fill-color:#ffffff !important;
}
        [data-testid="stAlert"] { background:rgba(18,38,63,.95) !important; border:1px solid #385373 !important; }
        [data-testid="stAlert"] p { color:#e1edfc !important; }
        hr { border-color:#2a405b !important; }
        .hub-eyebrow { color:#54c6ff; font-size:.72rem; font-weight:800; letter-spacing:.18em; }
        .hub-subtitle { color:#a9bdd5; font-size:.92rem; margin-top:-.35rem; }
        .safety-strip { border:1px solid #1b775e; background:rgba(9,85,59,.22); color:#63e5aa; border-radius:9px; padding:10px 14px; margin:.7rem 0 1rem; font-size:.78rem; font-weight:800; letter-spacing:.055em; }
        .engine-card { display:block; min-height:150px; padding:18px; border:1px solid #294560; border-radius:13px; background:linear-gradient(145deg,rgba(20,43,70,.96),rgba(9,22,39,.96)); text-decoration:none !important; }
        .engine-card:hover { border-color:#1687ff; background:linear-gradient(145deg,#153b63,#0c2037); }
        .engine-card .kicker { color:#67c9ff; font-size:.7rem; font-weight:800; letter-spacing:.1em; }
        .engine-card .name { color:#eef5ff; font-size:1.1rem; font-weight:850; margin:.55rem 0; }
        .engine-card .detail { color:#a8bed5; font-size:.82rem; line-height:1.45; }
        .workspace-open-link {
            display:inline-block; margin-top:.7rem; padding:9px 13px;
            border:1px solid #1687ff; border-radius:8px; background:#075bd8;
            color:#ffffff !important; font-size:.78rem; font-weight:800;
            text-decoration:none !important;
        }
        .workspace-open-link:hover { background:#1475eb; color:#ffffff !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def main() -> None:
    st.set_page_config(
        page_title="Trading Intelligence Control Centre",
        page_icon="📈",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_theme()

    st.sidebar.markdown("## TRADING INTELLIGENCE")
    st.sidebar.caption("CONTROL CENTRE")
    st.sidebar.success("PAPER / READ-ONLY")
    st.sidebar.markdown("**Broker order placement:** DISABLED")
    st.sidebar.caption("Buying, Selling and Equity Scanner remain independent engines.")

    st.markdown("<div class='hub-eyebrow'>ONE BROWSER TAB · THREE INDEPENDENT ENGINES</div>", unsafe_allow_html=True)
    st.title("TRADING INTELLIGENCE CONTROL CENTRE")
    st.markdown(
        "<div class='hub-subtitle'>A single navigation point for Options Buying, Options Selling and the Equity Scanner</div>",
        unsafe_allow_html=True,
    )
    st.markdown(
        "<div class='safety-strip'>PAPER MODE &nbsp; · &nbsp; READ-ONLY MARKET DATA "
        "&nbsp; · &nbsp; BROKER ORDER PLACEMENT: DISABLED &nbsp; · &nbsp; MANUAL EXECUTION ONLY</div>",
        unsafe_allow_html=True,
    )

    # Native Streamlit containers keep the card titles and descriptions visible.
    # A simple target=_self anchor preserves the one-browser-tab navigation.
    cols = st.columns(3)
    for col, workspace in zip(cols, WORKSPACES):
        ready = app_is_ready(workspace["port"])
        with col:
            with st.container(border=True):
                st.markdown(f"### {workspace['name']}")
                if ready:
                    st.markdown("**STATUS:** :green[READY]")
                else:
                    st.markdown("**STATUS:** :orange[STARTING / OFFLINE]")
                st.write(workspace["detail"])
                st.markdown(
                    f"<a class='workspace-open-link' href='{workspace['url']}' target='_self'>"
                    "OPEN WORKSPACE &rarr;</a>",
                    unsafe_allow_html=True,
                )

    st.divider()
    st.subheader("BROKER CONNECTION — READ-ONLY MARKET DATA")
    st.caption(
        "Select one provider and launch its local connection console. Credentials stay in your "
        "local ignored .env file; enter any requested OTP only in the broker console."
    )

    angel_status = load_feed_status(ANGELONE_STATUS_FILE)
    mstock_status = load_feed_status(MSTOCK_STATUS_FILE)
    angel_active = feed_is_active(angel_status)
    mstock_active = feed_is_active(mstock_status)
    angel_process = st.session_state.get("angelone_feed_process")
    mstock_process = st.session_state.get("mstock_feed_process")
    angel_owned = angel_process is not None and angel_process.poll() is None
    mstock_owned = mstock_process is not None and mstock_process.poll() is None
    angel_running = angel_active or angel_owned
    mstock_running = mstock_active or mstock_owned

    provider_col, status_col = st.columns([1.15, 2])
    with provider_col:
        provider = st.selectbox("Broker provider", ["Angel One", "m.Stock"], key="broker_provider_choice")
        st.caption("Only one provider may be launched from this control centre at a time.")
    with status_col:
        left, right = st.columns(2)
        left.metric(
            "Angel One · socket / ticks",
            f"{str(angel_status.get('connection', 'NOT STARTED')).upper()} / "
            f"{str(angel_status.get('status', 'UNKNOWN')).upper()}",
        )
        right.metric(
            "m.Stock · socket / ticks",
            f"{str(mstock_status.get('connection', 'NOT STARTED')).upper()} / "
            f"{str(mstock_status.get('status', 'UNKNOWN')).upper()}",
        )

    other_running = mstock_running if provider == "Angel One" else angel_running
    selected_running = angel_running if provider == "Angel One" else mstock_running
    selected_status = angel_status if provider == "Angel One" else mstock_status
    selected_process = angel_process if provider == "Angel One" else mstock_process

    if angel_running and mstock_running:
        st.error("Both provider feeds currently appear active. Do not launch another connection. Stop one feed from its owning console first.")
    elif other_running:
        st.warning(f"The other provider is already active. Stop it before connecting {provider}.")

    if selected_running:
        connection_label = str(selected_status.get("connection", "STARTING")).upper()
        health_label = str(selected_status.get("status", "UNKNOWN")).upper()
        if feed_is_active(selected_status):
            st.success(
                f"{provider} exchange feed: RECEIVING · "
                f"ticks: {int(selected_status.get('tick_count', 0) or 0)} · "
                f"last tick: {selected_status.get('last_tick_ist', 'not received')}"
            )
        else:
            st.warning(
                f"{provider} socket: {connection_label} · exchange-tick health: {health_label}. "
                "Do not treat this connection as live market data until fresh ticks resume. "
                f"Last tick: {selected_status.get('last_tick_ist', 'not received')}."
            )
        if selected_process is not None and selected_process.poll() is None:
            if st.button(f"DISCONNECT {provider.upper()} · READ ONLY", key="disconnect_selected_broker"):
                try:
                    if sys.platform == "win32":
                        selected_process.send_signal(signal.CTRL_BREAK_EVENT)
                    else:
                        selected_process.send_signal(signal.SIGINT)
                    st.info("Stop request sent. The feed will save its final status and exit.")
                except Exception as exc:
                    st.error(f"Could not stop {provider}: {type(exc).__name__}: {exc}")
        else:
            st.caption("This feed is owned by another console/process. Stop it from that original console.")
    else:
        if st.button(f"CONNECT {provider.upper()} · READ ONLY", type="primary", disabled=other_running, key="connect_selected_broker"):
            try:
                started = launch_feed(provider)
                if provider == "Angel One":
                    st.session_state["angelone_feed_process"] = started
                else:
                    st.session_state["mstock_feed_process"] = started
                st.success(f"{provider} connection console launched (PID {started.pid}). Complete any broker authentication prompt in that console.")
            except Exception as exc:
                st.error(f"Could not launch {provider}: {type(exc).__name__}: {exc}")

    st.markdown("**Broker order placement: DISABLED**")
    st.caption(
        "Connection/authentication does not mean live ticks are flowing. Verify connection and last-tick timestamps. "
        "m.Stock credentials must already be configured locally in Trading-OS-v12/.env; never paste API keys, passwords or OTPs into chat."
    )

    st.divider()
    st.subheader("LOCKED DAILY MARKET STRUCTURE")
    st.caption(
        "Read-only pre-open snapshots for NIFTY, BANKNIFTY and SENSEX. "
        "Missing or invalid maps are never replaced with stale or cross-index data."
    )
    map_status = read_market_map_status()
    map_cols = st.columns(3)
    for map_col, symbol in zip(map_cols, ("NIFTY", "BANKNIFTY", "SENSEX")):
        item = map_status[symbol]
        with map_col:
            with st.container(border=True):
                st.markdown(f"**{symbol}**")
                state = item["status"]
                if state == "LOCKED":
                    st.success(f"LOCKED · {item.get('session_date')}")
                    st.caption(f"Generated: {item.get('generated_at_ist', 'unknown')}")
                    cpr = item.get("cpr", {})
                    if cpr:
                        st.write(
                            f"CPR Pivot: {cpr.get('pivot', '—')} · "
                            f"TC: {cpr.get('tc', '—')} · BC: {cpr.get('bc', '—')}"
                        )
                    prev = item.get("previous_session", {})
                    if prev:
                        st.write(
                            f"PDH: {prev.get('pdh', '—')} · "
                            f"PDL: {prev.get('pdl', '—')}"
                        )
                    st.caption(
                        f"Timeframes: {', '.join(item.get('timeframes_used', [])) or 'not listed'} "
                        f"· Zones: {len(item.get('zones', []))}"
                    )
                    if item.get("warnings"):
                        st.warning(" · ".join(str(x) for x in item["warnings"]))
                elif state == "MISSING":
                    st.warning("MAP NOT GENERATED")
                    st.caption(item.get("message", "No locked map for this session."))
                else:
                    st.error("MAP INVALID")
                    st.caption(item.get("message", "Snapshot validation failed."))


    st.divider()
    st.subheader("INDEX MARKET STRUCTURE · 5-MINUTE PRICE CHART")
    st.caption(
        "Completed Angel One index spot candles with the immutable pre-open market map. "
        "The chart is diagnostic context, not an entry signal. Stale data is labelled."
    )
    chart_symbol = st.selectbox(
        "Chart underlying", ["NIFTY", "BANKNIFTY", "SENSEX"],
        key="market_structure_chart_underlying",
    )
    chart_col, option_col = st.columns([2, 1])
    with option_col:
        show_fib_extensions = st.checkbox(
            "Show Fibonacci extensions", value=False, key="chart_fib_extensions"
        )
        show_wave_overlay = st.checkbox(
            "Show Elliott Wave labels", value=False, key="chart_elliott_overlay"
        )
    @st.fragment(run_every=5)
    def render_live_index_chart() -> None:
        # Refresh the immutable map lookup inside the fragment so a map
        # generated after the dashboard first opened becomes visible without
        # requiring a full-page rerun.
        live_map_status = read_market_map_status()
        chart_map = live_map_status[chart_symbol]
        if chart_map.get("status") != "LOCKED":
            st.warning(
                f"{chart_symbol}: no valid locked pre-open map for today's session. "
                "The combined market-structure chart is withheld."
            )
            return

        chart_day = datetime.now(IST).date()
        chart_path = ROOT / "reports" / "angelone_live" / f"index_{chart_day.isoformat()}_5m.csv"
        try:
            feed_status = load_feed_status(ANGELONE_STATUS_FILE)
            index_spot_tokens = feed_status.get("index_spot_tokens", {})
            expected_token = (
                index_spot_tokens.get(chart_symbol)
                if isinstance(index_spot_tokens, dict) else None
            )
            if expected_token is None:
                raise ValueError(
                    "Angel One feed status has no verified spot-token mapping for this index."
                )
            candles, candle_health = read_live_index_candles(
                chart_path, chart_symbol, chart_day, datetime.now(IST),
                expected_token=str(expected_token),
            )
            if candle_health["status"] == "STALE":
                st.warning(
                    "Angel One index candles are stale. The last completed candle is shown for reference only; "
                    f"last exchange tick: {candle_health['last_tick_ist']}."
                )
            elif candle_health["status"] == "FRESH":
                st.success(
                    f"Angel One feed · FRESH · last exchange tick {candle_health['last_tick_ist']} "
                    f"· {len(candles)} completed candles · auto-refresh 5s"
                )
            figure = build_market_structure_figure(
                candles,
                chart_map["market_map"],
                title=f"{chart_symbol} · 5-minute · locked daily structure",
                show_fibonacci_extensions=show_fib_extensions,
                show_elliott_wave=show_wave_overlay,
            )
            st.plotly_chart(figure, use_container_width=True)
            st.caption(
                "CPR, PDH/PDL, PWH/PWL, support/resistance zones, trendlines, channels, "
                "consolidation candidates, Fibonacci levels and EMA context are calculated "
                "from completed historical bars. Elliott labels are optional research annotations. "
                "This diagnostic chart uses the Angel One spot-candle file; it does not draw into the broker's native chart."
            )
        except (OSError, ValueError, RuntimeError) as exc:
            st.info(
                f"Chart unavailable: {type(exc).__name__}: {exc}. "
                "Check that the read-only Angel One feed has produced completed index candles."
            )

    render_live_index_chart()

    show_elliott = st.checkbox(
        "Show optional Elliott Wave research candidates",
        value=False,
        key="show_elliott_wave_candidates",
        help="Displays only rule-validated candidate counts from confirmed daily, 4H and 1H pivots. It is not a trading signal.",
    )
    if show_elliott:
        st.markdown("#### ELLIOTT WAVE · OPTIONAL RESEARCH CONTEXT")
        st.caption(
            "Confirmed swing pivots only. Invalid or incomplete patterns remain UNCLEAR. "
            "Alternates are shown separately; no count is a forecast or standalone trade trigger."
        )
        wave_cols = st.columns(3)
        for wave_col, symbol in zip(wave_cols, ("NIFTY", "BANKNIFTY", "SENSEX")):
            item = map_status[symbol]
            with wave_col:
                st.markdown(f"**{symbol}**")
                if item.get("status") != "LOCKED":
                    st.caption("Unavailable: no valid locked map for this session.")
                    continue
                wave_map = item.get("elliott_wave", {})
                timeframe_results = wave_map.get("timeframes", {})
                if not timeframe_results:
                    st.caption("UNCLEAR · no Elliott analysis in this snapshot.")
                    continue
                for timeframe in ("1d", "4h", "1h"):
                    result = timeframe_results.get(timeframe, {"status": "UNCLEAR", "candidates": []})
                    st.write(f"**{timeframe.upper()} · {result.get('status', 'UNCLEAR')}**")
                    candidates = result.get("candidates", [])
                    if not candidates:
                        st.caption(result.get("note", "No rule-valid candidate sequence."))
                        continue
                    for alternate_index, candidate in enumerate(candidates, start=1):
                        labels = candidate.get("labels", [])
                        wave_path = " → ".join(
                            f"{point.get('wave_label', '?')} ({float(point.get('price', 0)):,.2f})"
                            for point in labels
                        )
                        heading = (
                            f"Alternate {alternate_index}"
                            if len(candidates) > 1
                            else "Candidate"
                        )
                        st.caption(
                            f"{heading} · {candidate.get('direction', 'UNCLEAR')} · "
                            f"confirmed through {candidate.get('confirmed_through', 'unknown')}"
                        )
                        st.write(wave_path or "Labels unavailable")
                st.caption(wave_map.get("disclaimer", "Research context only; not a trading signal."))

    st.divider()
    st.caption(
        "Choose any engine card above. Its top navigation bar lets you move to the other workspaces "
        "or return here in the same browser tab. The three paper books and risk settings are not merged."
    )


if __name__ == "__main__":
    main()
