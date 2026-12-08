# Trading-OS-v12
    Professional AI-powered NSE Swing Trading Scanner with Institutional Filters, Options Analytics, Telegram Alerts, and GitHub Automation.

## Angel One live market-data feed

The Stock Radar has a read-only Angel One SmartAPI connector and a local 5-minute
NSE equity candle builder. It subscribes to NSE cash EQ Snap Quote data for the
official Nifty Total Market universe (Nifty 500 + Nifty Microcap 250), covering
large-, mid-, small- and micro-cap segments (approximately 750 stocks). The
Angel One feed uses one Snap Quote mode per mapped NSE cash-equity token, within
the documented 1,000 token-mode subscription quota. It does not place, modify,
or cancel orders.

1. Copy `.env.example` to `.env` in the repository root.
2. Fill `ANGELONE_API_KEY`, `ANGELONE_CLIENT_CODE`, `ANGELONE_PIN`, and
   `ANGELONE_TOTP_SECRET` locally. Do not commit or share `.env`.
3. Install requirements with the project's Python 3.11 virtual environment.
4. Start `python run_angelone_feed.py` before the NSE cash session and keep the
   computer and internet connected.
5. The local feed writes 5-minute candles and connection health under the ignored
   `reports/angelone_live/` directory. The Stock Radar dashboard displays this
   health state.

The first tick for a symbol is explicitly marked as a partial volume baseline.
Do not use a scan until connection, token coverage, candle freshness, and volume
quality checks have passed. The live feed connector and both daily-timeframe swing scans use the same
Nifty Total Market universe. Liquidity and data-quality gates remain active;
being included in the universe does not make a stock a trade candidate.


## Single-tab Trading Intelligence Control Centre

Use one browser tab for all three independent workspaces: Options Buying,
Options Selling, and the Equity Scanner. Each workspace remains a separate
Streamlit process with its own strategy logic, risk controls, paper ledger,
data files and broker read-only configuration. The Control Centre opens each selected workspace in the same browser tab
using a shared navigation bar; it does not merge accounts or strategy state
and does not expose broker order placement.

On Windows PowerShell, run this from the repository folder:

```powershell
.\Start_Trading_Intelligence_Hub.ps1
```

The launcher starts or reuses the three workspaces on local ports 8512, 8513
and 8514, then opens the Control Centre at http://127.0.0.1:8510. It leaves existing dashboards on ports 8502 and 8503 untouched. Logs are written outside the repository under the user's LocalAppData folder.

Choose Buying, Selling or Equity Scanner from the Control Centre's engine
cards. Every workspace has the same top navigation links, which target the
current browser tab; no separate browser tabs are opened.
All applications remain bound to 127.0.0.1. Market data is read-only and
broker order placement remains disabled.

## m.Stock Type A read-only market-data connector

Trading OS can also run a separate m.Stock Type A quote feed. It uses the official
m.Stock Type A authentication and market-data interfaces, but the local adapter
exposes only authentication, instrument metadata, quotes, historical candles and
market-data WebSocket streaming. It does not expose order placement, modification
or cancellation methods.

1. Run `python tools/configure_mstock_typea.py` from this repository. The helper
   asks for the API key and whether the account uses TOTP. For TOTP, it does not
   ask for an authenticator seed, username or password. For SMS OTP, it asks for
   the username and password.
2. Start the independent feed with `python run_mstock_feed.py`. In TOTP mode,
   enter the current six-digit code displayed by the mobile authenticator when
   prompted. The code is used only for that authentication attempt and is never
   written to `.env`. In SMS mode, enter the SMS OTP when prompted.
3. The m.Stock feed uses its own instrument master and token map and writes
   provider-specific snapshots and 5-minute candles under
   %USERPROFILE%\\.trading_intelligence\\mstock_shared\\ and
   `reports/mstock_live/`. It does not reuse Angel One instrument tokens or
   open another Angel One socket.
4. Stop the m.Stock feed with Ctrl+C in its console. Its API access token
   expires within 12 hours or at midnight, whichever occurs first; restart or
   authenticate again when required.

The two providers remain independently identified in their saved data. Do not
treat one broker's token as the other's token, and do not combine their ticks
until the unified data router has checked symbol mapping, timestamps and
freshness. Broker order placement remains disabled.
