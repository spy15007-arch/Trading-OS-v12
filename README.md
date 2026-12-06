# Trading-OS-v12
    Professional AI-powered NSE Swing Trading Scanner with Institutional Filters, Options Analytics, Telegram Alerts, and GitHub Automation.

## Angel One live market-data feed

The Stock Radar has a read-only Angel One SmartAPI connector and a local 5-minute
NSE equity candle builder. It subscribes to NSE cash EQ Snap Quote data for the
Nifty 50 + Next 50 + Midcap 150 + Smallcap 250 universe. It does not place,
modify, or cancel orders.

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
quality checks have passed. The live feed connector is separate from the existing
daily-history swing radar.
