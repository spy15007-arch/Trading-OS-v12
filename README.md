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
