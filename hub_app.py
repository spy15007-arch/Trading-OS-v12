"""Single-tab local control centre for three independent Trading OS engines."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import streamlit as st

ROOT = Path(__file__).resolve().parent
LIVE_STATUS_FILE = ROOT / "reports" / "angelone_live" / "feed_status.json"

WORKSPACES = {
    "Options Buying": {
        "port": 8512,
        "description": "Independent index-options buying engine and paper book",
        "alt": "Options buying workspace",
    },
    "Options Selling": {
        "port": 8513,
        "description": "Independent defined-risk selling engine and paper ledger",
        "alt": "Options selling workspace",
    },
    "Equity Scanner": {
        "port": 8514,
        "description": "Nifty Total Market swing radar and Angel One intraday scanner",
        "alt": "Equity scanner workspace",
    },
}


def app_is_ready(port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1.5) as response:
            return response.status == 200
    except (OSError, URLError, TimeoutError):
        return False


def load_feed_status() -> dict:
    try:
        return json.loads(LIVE_STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def inject_theme() -> None:
    st.markdown(
        """
        <style>
        :root { color-scheme: dark; }
        html, body, [data-testid="stAppViewContainer"], .stApp,
        [data-testid="stMain"], [data-testid="stHeader"] {
            background:#07111f !important; color:#e8f0fb !important;
        }
        .stApp {
            background:radial-gradient(ellipse at 12% 0%,#132746 0%,#091525 38%,#050c16 100%) !important;
        }
        .block-container { max-width:1700px; padding-top:1rem; padding-bottom:2rem; }
        h1,h2,h3,h4,p,label,li,[data-testid="stMarkdownContainer"] { color:#e8f0fb !important; }
        [data-testid="stCaptionContainer"],small { color:#9fb2ca !important; }
        [data-testid="stSidebar"] { background:#081426 !important; border-right:1px solid #263e5a; }
        [data-testid="stMetric"] {
            background:rgba(18,37,61,.92) !important; border:1px solid #2b4562 !important;
            border-radius:11px !important; padding:12px !important;
        }
        [data-testid="stMetricLabel"] *,[data-testid="stMetricValue"] * { color:#edf4ff !important; }
        [data-testid="stRadio"] label { color:#dce8f7 !important; font-weight:650 !important; }
        [data-testid="stAlert"] { background:rgba(18,38,63,.95) !important; border:1px solid #385373 !important; }
        [data-testid="stAlert"] p { color:#e1edfc !important; }
        hr { border-color:#2a405b !important; }
        .hub-eyebrow { color:#54c6ff; font-size:.72rem; font-weight:800; letter-spacing:.18em; }
        .hub-subtitle { color:#a9bdd5; font-size:.92rem; margin-top:-.35rem; }
        .safety-strip {
            border:1px solid #1b775e; background:rgba(9,85,59,.22); color:#63e5aa;
            border-radius:9px; padding:10px 14px; margin:.7rem 0 1rem;
            font-size:.78rem; font-weight:800; letter-spacing:.055em;
        }
        .engine-card {
            background:linear-gradient(145deg,rgba(20,43,70,.96),rgba(9,22,39,.96));
            border:1px solid #294560; border-radius:13px; padding:16px; min-height:125px;
        }
        .engine-card .kicker { color:#8faac7; font-size:.7rem; font-weight:800; letter-spacing:.1em; }
        .engine-card .name { color:#eef5ff; font-size:1.05rem; font-weight:850; margin:.35rem 0; }
        .engine-card .detail { color:#a8bed5; font-size:.82rem; line-height:1.4; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_overview() -> None:
    feed = load_feed_status()
    st.markdown("<div class='hub-eyebrow'>ONE LOCAL APP · THREE INDEPENDENT ENGINES</div>", unsafe_allow_html=True)
    st.title("TRADING INTELLIGENCE CONTROL CENTRE")
    st.markdown(
        "<div class='hub-subtitle'>Buying · Selling · Equity Radar — one browser tab, one consistent workspace</div>",
        unsafe_allow_html=True,
    )
    st.markdown(
        "<div class='safety-strip'>PAPER MODE &nbsp; · &nbsp; READ-ONLY MARKET DATA "
        "&nbsp; · &nbsp; BROKER ORDER PLACEMENT: DISABLED &nbsp; · &nbsp; MANUAL EXECUTION ONLY</div>",
        unsafe_allow_html=True,
    )

    columns = st.columns(3)
    for column, (name, details) in zip(columns, WORKSPACES.items()):
        ready = app_is_ready(details["port"])
        with column:
            st.markdown(
                "<div class='engine-card'>"
                f"<div class='kicker'>{'ENGINE ONLINE' if ready else 'ENGINE NOT STARTED'}</div>"
                f"<div class='name'>{name}</div>"
                f"<div class='detail'>{details['description']}</div>"
                "</div>",
                unsafe_allow_html=True,
            )
            st.metric("Workspace service", "READY" if ready else "OFFLINE")

    st.divider()
    st.subheader("Angel One — Equity Live Feed")
    feed_cols = st.columns(4)
    connection = str(feed.get("connection", "NOT STARTED")).upper()
    feed_state = str(feed.get("status", "UNKNOWN")).upper()
    feed_cols[0].metric("Connection", connection)
    feed_cols[1].metric("Feed health", feed_state)
    feed_cols[2].metric("Mapped NSE stocks", int(feed.get("mapped_instruments", feed.get("expected_instruments", 0)) or 0))
    feed_cols[3].metric("Ticks received", int(feed.get("tick_count", 0) or 0))
    if connection != "CONNECTED" or feed_state != "RECEIVING":
        st.warning(
            "The equity feed has not yet been confirmed as receiving fresh market ticks. "
            "Do not treat intraday signals as live until feed health is RECEIVING."
        )
    if feed.get("error"):
        st.error(str(feed["error"]))
    if feed:
        st.caption(
            f"Last update: {feed.get('updated_at_ist', 'unknown')} · "
            f"Last tick: {feed.get('last_tick_ist', 'not received')} · "
            f"Universe: {feed.get('universe_size', 'unknown')} · "
            f"Unmapped: {feed.get('unmapped_count', 'unknown')}"
        )
    else:
        st.info("Equity feed status will appear here after the local Angel One feed runner is started.")

    st.divider()
    st.subheader("Choose a workspace")
    st.write(
        "Use the left-hand workspace selector to move between the complete Buying, Selling "
        "and Equity Scanner screens without opening another browser tab."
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
    page = st.sidebar.radio(
        "WORKSPACE",
        ["Overview", *WORKSPACES.keys()],
        index=0,
        key="hub_workspace",
    )
    st.sidebar.divider()
    st.sidebar.markdown("**GLOBAL SAFETY STATUS**")
    st.sidebar.success("PAPER / READ-ONLY")
    st.sidebar.markdown("**Broker order placement:** DISABLED")
    st.sidebar.caption("The three engines keep separate strategies, risk settings, paper ledgers and reports.")

    if page == "Overview":
        render_overview()
        return

    details = WORKSPACES[page]
    port = details["port"]
    st.markdown("<div class='hub-eyebrow'>TRADING INTELLIGENCE CONTROL CENTRE</div>", unsafe_allow_html=True)
    st.title(page.upper())
    st.caption(details["description"])
    st.markdown(
        "<div class='safety-strip'>PAPER MODE · READ-ONLY DATA · NO AUTOMATIC BROKER ORDERS</div>",
        unsafe_allow_html=True,
    )

    if not app_is_ready(port):
        st.error(f"The {page} service is not responding on local port {port}.")
        st.info("Run Start_Trading_Intelligence_Hub.ps1 from the Trading-OS-v12 folder to start or reuse all three local workspaces.")
        return

    st.iframe(
        f"http://127.0.0.1:{port}/?embed=true",
        width="stretch",
        height=1550,
        tab_index=0,
        alt=details["alt"],
    )


if __name__ == "__main__":
    main()
