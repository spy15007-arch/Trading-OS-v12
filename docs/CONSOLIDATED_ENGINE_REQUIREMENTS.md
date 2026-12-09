# Trading OS — Consolidated Engine Requirements

Last consolidated: 2026-12-08
Status: requirements baseline; implementation must be verified independently.

## 1. Non-negotiable safety and execution boundaries
- All broker integrations are strictly read-only. No order placement, modification, cancellation, or live execution APIs. Every dashboard must display: **Broker order placement: DISABLED**.
- Paper trading is a simulated ledger only. It must never send broker orders or automatically take real positions.
- The user approves every paper entry with one button. Once approved, the system automatically records, monitors, accounts for costs, and closes the simulated trade according to the configured paper rules.
- Underlyings for index options: NIFTY 50, BANK NIFTY, SENSEX only. India VIX is a volatility/risk-regime reference feed only; no VIX options.
- Buying and selling engines, risk controls, ledgers, and performance reports remain independent. A shared Control Centre is permitted.
- Up to six opportunities may be presented; zero is acceptable. An 80% positive-trade rate is a research target only, never a promise or guarantee.
- Reject stale, incomplete, illiquid, or inconsistent data. Never invent quotes, strikes, levels, confidence, fills, or trade outcomes.

## 2. Options Buying workflow
1. The buying engine independently analyses the eligible indices and option chain.
2. It recommends LONG CE or LONG PE and ranks the best contract/strike/expiry using fresh executable-side quotes, liquidity, spread, volume/OI, IV, Greeks where reliable, underlying structure, volatility regime, and risk/reward.
3. Show the primary contract and up to two alternatives, with explicit reasons and data freshness. No trade is valid when no contract passes the gates.
4. The user presses **BUY THIS STRIKE — PAPER**. This is the only entry approval. The system then automatically records the simulated entry in the buying ledger; no manual ledger form is required.
5. Simulated long-option entry uses the ask side (with configured slippage); exit valuation uses the bid side (with configured slippage), with charges/taxes included in net P&L.
6. Start protective trailing-stop management from the beginning of the trade. The stop may tighten as price advances and at target milestones; it must never loosen.
7. Targets are milestones, not mandatory full exits. If momentum continues after targets, keep the permitted remainder open and trail it. Support partial profit booking where contract lot quantity allows it.
8. Provide **EXIT NOW — PAPER** and **HOLD** controls. A user-requested early exit is always allowed and recorded as MANUAL_EARLY_EXIT.
9. The engine may automatically close the paper trade before the trailing stop when a sufficiently confirmed, evidence-based reversal is detected. If no confirmed early reversal occurs, the trailing stop remains protective exit. Also enforce configured time/session exits.
10. If data becomes stale or disconnects, mark the position UNMONITORED, raise a visible alert, preserve the last valid stop, and apply a documented fail-safe policy. Never claim an exit without a valid recorded simulated fill.
11. Every exit records its reason: MANUAL_EARLY_EXIT, ENGINE_REVERSAL, TRAILING_STOP, TARGET/PROFIT_RULE, TIME_EXIT, or DATA_FAILSAFE as applicable. Report net P&L after costs.

## 3. Options Selling workflow
- Selling engine independently recommends a defined-risk strategy and complete set of strikes/legs, expiry, quantity, credit/debit, max profit, max loss, breakeven and risk checks.
- Initial supported structures: Bull Put Spread, Bear Call Spread, Iron Condor. Validate all legs atomically; no partial paper entry if any leg fails.
- User presses **EXECUTE STRATEGY — PAPER**. System automatically records all legs and costs in the separate selling ledger.
- Maintain separate selling risk limits, entry/exit rules, paper ledger, and performance analytics. Existing configured controls (including defined-risk-only, quote freshness, spread limits, time cutoffs and DTE rules) must be preserved and verified against repository configuration.
- India VIX is a regime/risk filter only, never an options underlying.

## 4. Daily market-structure map and reference chart
Target visual reference: user's previously shared Gold Spot/US Dollar chart with channel lines, shaded support/resistance/pivot/range zones, dynamic EMA 5/20/50 support/resistance, arrows/reaction markers, Fibonacci levels, and PWL labels.

### Fixed daily map
- Calculate once from validated, completed historical candles before the NSE session; publish by 09:15 Asia/Kolkata. Resolve each spot token from the current Angel One instrument master and verify that the token maps to the exact requested index/exchange before requesting history.
- Lock the daily structure map for the whole session. Do not recalculate or move daily CPR, support/resistance blocks, major trendlines/channels, Fibonacci anchors, or previous-period levels on each live candle.
- Refresh for the next trading session only. If pre-market data is unavailable, stale, incomplete, or invalid, mark the map unavailable/incomplete rather than fabricating levels.
- Analyse Daily, 4-hour, 1-hour, 15-minute, and 5-minute timeframes. Higher timeframes establish major structure; lower timeframes refine it and must not automatically overrule stronger higher-timeframe evidence.
- Include daily CPR (Pivot, TC, BC) from the previous completed session; previous day/week high and low (PDH/PDL/PWH/PWL); all-time high/low only where sufficient reliable history exists; multi-timeframe support/resistance zones; support/resistance role reversal; consolidation/range zones; bullish/bearish ascending and descending parallel channels; confirmed trendlines; and Fibonacci retracements AND extensions only when valid swing anchors exist.
- The main price-chart visual specification follows the user's Chat 37 Gold Spot/US Dollar reference: shaded support/resistance blocks, current pivot/support/resistance zones, range/consolidation boundaries, channel boundaries, trendlines, dynamic EMA support/resistance, price-reaction arrows/markers, breakout/retest markings, Fibonacci levels and clear PWL/PDH/PDL/PWH/ATH/ATL labels where data supports them. These are price-chart overlays, not a requirement to crowd the screen with oscillator panes.
- Zones must expose role-reversal state (e.g. support tested/broken and acting as resistance, or resistance broken and acting as support), touch/reaction evidence and status such as active, tested, weakening, broken or invalidated. Do not draw a reversal state unless later price action confirms it.
- Add an optional 1-minute chart view for entry timing in the same chart workspace. It is supplementary; the five core timeframes (1D, 4H, 1H, 15m, 5m) remain the structure-analysis foundation and the 1m view cannot override higher-timeframe evidence.
- Keep the chart neat and simple: one dominant price chart, simple timeframe selector, restrained consistent colours, distinct line styles, non-overlapping labels and visibility controls. Show the full structure context by default without a seven-chart grid; keep detailed indicator panes and secondary analytics compact or on demand.
- Trendlines/channels must be anchored to confirmed swing points and explain their evidence. Avoid repainting. Distinguish active, tested, weakening, broken, and invalidated zones.
- Show zone boundaries, source timeframes, confluence evidence, age/touches, distance from current price, and a calibrated evidence score. A score is not a probability or guarantee.
- Keep a separate live layer for price, completed-candle indicators, EMA 5/20/50 support/resistance, volume and momentum. Live indicators may update without moving the locked daily map.
- Elliott Wave must be included as an optional, selectable overlay on the main price chart (not forced on by default). Use confirmed Daily/4H/1H swing pivots only and retain each pivot confirmation timestamp to prevent look-ahead. Validate standard impulse constraints (wave 2 cannot pass wave 1 origin; wave 3 cannot be the shortest motive wave; wave 4 cannot overlap wave 1 territory). Show wave labels and degree/context only when the swing structure supports a defensible count; retain alternate counts or return "UNCLEAR" when ambiguous/incomplete. Keep labels readable and non-overlapping, distinguish rule-validated candidates from speculative alternatives, and never base a high-confidence trade solely on Elliott Wave counting.

## 5. Strategy and market-analysis integration
- Buying and selling may consume the same validated daily market-structure map, but retain independent strategy decisions, risk rules, ledgers, and reports.
- Buying entry/exit analysis combines fixed structure with live five-minute trend and one-minute execution/momentum context.
- Near support/resistance, require confirmation; do not assume a zone will hold. A breakout/retest or rejection must be evidenced.
- The engine must be able to recommend NO TRADE and explain why.

## 6. Equity scanner
- Daily BTST/swing workflow, not intraday recommendations.
- Preserve broad market coverage and explicitly report unmapped, stale, missing, or invalid histories. Never imply complete coverage if partial.
- Telegram output must clearly state it is not an intraday signal.

## 7. PowerShell / Windows delivery
- Target Windows PowerShell 5.1 and Python 3.11 virtual environment.
- Provide one consolidated, copy/paste PowerShell update/validation/launch sequence when a milestone is ready.
- Do not require the user to paste credentials, API keys, passwords, OTPs, or TOTP seeds into chat. Secrets stay in local ignored .env/config.
- Do not stop/restart running dashboards or feed processes without an explicit need and clear warning.
- GitHub changes do not update the user's local Windows checkout. The user must pull the reviewed changes before running them locally.

## 8. Definition of done
- Unit and integration tests for entry approval, automatic ledger recording, strike ranking, quote freshness, spread/lot validation, costs, partial exits, trailing-stop monotonicity, reversal exits, data disconnects, session exits, audit events, and independent buying/selling ledgers.
- Deterministic tests using fixtures; no live broker calls in CI.
- Compile checks and full test suite pass.
- UI tests or manual acceptance checklist verifies one-click paper entry, automatic record, exit controls, chart overlays, daily map lock, and persistent audit/performance reports.
- Dashboard permanently shows broker order placement disabled.
- A feature is not called complete until implementation and tests are verified. Requirements written here are not evidence that a feature already exists.
