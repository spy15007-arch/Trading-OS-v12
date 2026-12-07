"""Single-tab local control centre and navigation home for three independent engines."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import streamlit as st

ROOT = Path(__file__).resolve().parent
LIVE_STATUS_FILE = ROOT / "reports" / "angelone_live" / "feed_status.json"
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
    st.subheader("ANGEL ONE — SHARED MARKET DATA FEED")
    feed = load_feed_status()
    metrics = st.columns(4)
    connection = str(feed.get("connection", "NOT STARTED")).upper()
    feed_health = str(feed.get("status", "UNKNOWN")).upper()
    metrics[0].metric("Connection", connection)
    metrics[1].metric("Feed health", feed_health)
    metrics[2].metric("Mapped NSE tokens", int(feed.get("mapped_instruments", feed.get("expected_instruments", 0)) or 0))
    metrics[3].metric("Ticks received", int(feed.get("tick_count", 0) or 0))

    if connection != "CONNECTED" or feed_health != "RECEIVING":
        st.warning(
            "The shared feed is not yet confirmed as receiving fresh market ticks. "
            "Do not treat intraday signals as live until feed health reports RECEIVING."
        )
    if feed.get("error"):
        st.error(str(feed["error"]))
    if feed:
        st.caption(
            f"Last update: {feed.get('updated_at_ist', 'unknown')} · "
            f"Last tick: {feed.get('last_tick_ist', 'not received')} · "
            f"Total Market universe: {feed.get('universe_size', 'unknown')} · "
            f"Unmapped: {feed.get('unmapped_count', 'unknown')}"
        )
    else:
        st.info("Feed status will appear here when the local Angel One equity feed runner has been started.")

    st.divider()
    st.caption(
        "Choose any engine card above. Its top navigation bar lets you move to the other workspaces "
        "or return here in the same browser tab. The three paper books and risk settings are not merged."
    )


if __name__ == "__main__":
    main()
