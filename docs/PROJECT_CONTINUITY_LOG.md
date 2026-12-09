# Trading OS — Project Continuity Log

Last updated: 2026-12-08 23:13 IST

This file is the durable GitHub project record. Update it whenever a decision changes, a feature is implemented, a test is run, or a milestone is completed.

## Canonical requirements
- See [CONSOLIDATED_ENGINE_REQUIREMENTS.md](CONSOLIDATED_ENGINE_REQUIREMENTS.md). This is the source of truth for the user's agreed safety boundaries and product behaviour.

## Repository and local environment
- Main repository: https://github.com/spy15007-arch/Trading-OS-v12
- Local Windows path: `C:\Users\ritay\Trading-OS-v12`
- Shell: Windows PowerShell 5.1
- Python: 3.11 in `.venv`
- Control Centre: 8510
- Options Buying: 8512
- Options Selling: 8513
- Equity Scanner: 8514
- Broker integrations are read-only. Keep secrets local in ignored configuration files.

## Verified prior milestone
- PR #15, "Stabilise EOD radar and add broker connection controls", was merged into main.
- Merge commit: `64c101580f6bb6be6c04f2e12f6d4d90f90c3f11`.
- At merge, CI reported 129 tests passed and compile checks passed.
- This GitHub merge did not pull code to the user's local Windows installation or restart local dashboards.

## Current workstream
- Branch: `project/engine-build-and-requirements-baseline`
- Purpose: preserve the consolidated requirements and implement the engines incrementally with testable milestones.
- Initial milestone: requirements baseline and project continuity record — committed on the development branch.
- Market-structure calculation foundation: CPR, PDH/PDL, PWH/PWL, multi-timeframe swing-zone clustering, trendline candidates, candidate parallel channels, and Fibonacci retracements with validated opposite swing anchors.
- Market-structure calculation head `75b33bb4ade76e6f730a61317ce179f58533f7bb`: both workflows passed (139 tests, compile checks). Chart-renderer head `a7d0b585ebc171ff7bc381f792f5e3e2b8150e09`: Trading OS v12 Tests passed (142 tests; compile check passed) and Trading OS quality checks passed.
- Next implementation milestones:
  1. Inspect and map current OS code plus the independent buying/selling repositories; identify existing ledgers and avoid duplicating them.
  2. Build/test the daily market-structure calculation service (CPR, PDH/PDL, PWH/PWL, multi-timeframe swing zones, channels/trendlines, Fibonacci validity, daily lock).
  3. Integrate fixed market map and live overlay into the options workspaces.
  4. Verify buying recommendation/strike ranking and one-click paper-entry lifecycle, automatic ledger recording, early exits, trailing stop, engine reversal exit, disconnect/time safeguards.
  5. Verify selling strategy/strike selection and one-click atomic paper entry/exit lifecycle in its independent ledger.
  6. Add end-to-end tests, UI acceptance checklist, and one consolidated PowerShell pull/validate/launch command.
  7. Merge only after CI and review pass; then provide the user one PowerShell update command.

## Work status (do not overstate)
- Requirements baseline: committed on development branch.
- Market-structure calculation foundation: implemented on development branch; CI passed. Zone labels require multi-timeframe confluence; trendlines distinguish two-anchor candidates from three-touch confirmations; parallel channels require confirmed boundaries and positive separation over overlapping time. A Plotly renderer now draws candles, fixed support/resistance blocks, CPR, PDH/PDL/PWH/PWL, trendlines, channels, Fibonacci, swing markers and optional EMA overlays. Renderer has tests and CI passed (142 tests). Not yet connected to live index historical candles or displayed in an options workspace.
- Complete buying/selling workflows: NOT YET VERIFIED end-to-end.
- Historical index adapter: implemented for Angel One SmartAPI read-only daily/1h/15m/5m intervals; derives 4h and 20m; validates OHLCV, exchange/token pairing, IST timestamps, session cutoff and request pacing; caches locally. The adapter and pre-open service have passed CI on the current PR head. Live broker data quality and six-timeframe coverage have NOT been verified against a live session.
- Pre-open map service: implemented to require all six timeframes and minimum history, calculate and immutably persist a map, fail closed on missing/insufficient inputs, and return an existing locked map without refreshing it. CI passed on the current PR head at commit `40942063ff2471763a280ce4488d91f5e4955d41` (including compile/quality checks). A weekday Windows Task Scheduler installer and one-shot pre-open runner are implemented on this branch; local installation and live-data verification are NOT YET DONE.
- Trailing/reversal automatic paper exits: NOT YET VERIFIED implemented.
- Local Windows checkout: user has not yet confirmed pulling the latest main.
- No broker order placement is permitted.

## Change log
- 2026-12-08: Created this continuity log and consolidated requirements from the user's prior decisions.
- 2026-12-08: Added deterministic market-structure calculation foundation and tests. Fixed malformed test import; CI passed (139 tests). Tightened confluence scoring, three-touch trendline validation, and channel overlap validation. Added Plotly chart renderer, dependency and tests; CI passed (142 tests plus compile checks).
- 2026-12-08: Added immutable per-index map storage; CI passed. Added Angel One historical index-candle adapter with six timeframe outputs and pre-open/session-close validation; corrected a partial-bar edge case; both workflows passed on commit `3432ce6bff048948244a93080fe88425539f1b32`. Added fail-closed pre-open orchestration service and tests; current PR head `0447f7f8dbdcb7f0e4d45c90d59189f9183f8212` is awaiting both CI workflows. No local machine changes were made.

## Chart-terminal architecture decision — 2026-12-08
- Product decision: Trading OS will NOT attempt to recreate a professional TradingView/broker chart terminal with Plotly. The Plotly renderer is retained only as a tested diagnostic/fallback component unless later evidence shows a practical user-facing need.
- Primary visual workspace: use the broker's native TradingView-powered chart terminal, initially Angel One; keep m.Stock as a secondary charting option. The engine must remain independent of either chart UI and continue to work if a chart provider is unavailable.
- Trading OS remains the analysis/control layer: ingest and validate candles/quotes; calculate the locked daily market-structure map and live analysis; rank opportunities; manage independent buying/selling paper ledgers, risk and monitoring; display freshness/health and explain signals.
- Chart integration must be read-only. Never connect a broker trading panel, enable broker order routing, or expose order actions. The dashboard must continue to state: "Broker order placement: DISABLED."
- Initial chart handoff should be via symbol/timeframe navigation and a compact levels/analysis panel. Investigate an optional TradingView Pine Script overlay for CPR, PDH/PDL, PWH/PWL, EMA and engine-calculated levels only after verifying Pine Editor/custom-indicator support in the exact broker chart environment. Do not assume Trading OS can push arbitrary drawings or backend data into a broker chart.
- Do not embed TradingView Advanced Charts as the default solution: it requires an approved library distribution, a separately maintained datafeed, and its feature set differs from TradingView's hosted website; Pine Script/alerts/Strategy Tester are not supported in that library. Trading Platform is broker-licensed. Revisit only if a legitimate licensing/access path and a reliable datafeed justify the cost.
- Angel One's own documentation describes TradingView charts, multi-chart/multi-timeframe layouts and drawing tools; it also documents direct chart trading. Therefore charting access must remain separate from its Trading Panel/broker connection. Drawings may be stored locally per browser/device, so the engine's canonical market map must persist independently in Trading OS.
- Consequence for implementation priorities: stop polishing Plotly aesthetics; prioritize reliable historical/live candle adapters, six-timeframe validation, daily map scheduling/persistence, chart handoff/overlay export, and complete buying/selling paper workflows with end-to-end tests.
- Sources reviewed: Angel One TradingView chart overview and drawing-tool support pages; TradingView Advanced Charts FAQ and Pine Script visual documentation. This is an architecture decision, not a claim that broker-chart Pine overlays or automatic external drawing injection have already been verified.

- 2026-12-08: Added a read-only market-map consumer interface and Control Centre status cards for NIFTY/BANKNIFTY/SENSEX; corrupt maps are shown as INVALID and missing maps remain MISSING. Added exact-session/session-lock reader tests.
- 2026-12-08: Corrected 4h resampling to align at 09:15 IST and aggregate each exchange session independently; added a two-session regression test. SmartAPI official historical docs list maximum request windows of 100 days for FIVE_MINUTE, 200 for FIFTEEN_MINUTE, 400 for ONE_HOUR and 2000 for ONE_DAY; current lookbacks are within those limits. Runner paces requests at 2.1 seconds to leave headroom below the documented 2 requests/second historical endpoint cap.
- 2026-12-08: Added `tools/generate_preopen_market_maps.py` and `tools/install_preopen_market_map_task.ps1`. The scheduled task runs weekdays at 08:35 IST while the Windows user is logged on; late runs fail closed. The runner uses local ignored Angel One credentials, read-only historical candles only, logs locally, and generates maps only for NIFTY, BANKNIFTY and SENSEX. The task has NOT been installed on the user's PC and live broker data has NOT yet been validated.
- 2026-12-08: Opened draft PR #2 in the Buying repo and draft PR #2 in the Selling repo to consume the shared map through a read-only JSON bridge. Both PRs are awaiting CI; existing paper ledgers and strategy engines are unchanged. No PR has been merged.

- 2026-12-08: Added NSE/BSE regular-session calendar guard for the 08:35 task. Weekends, exchange holidays and non-standard special-session hours are skipped; missing calendar data fails closed. Calendar package data can lag late exchange circulars, so this is a conservative offline gate, not an official live exchange-calendar feed.
- 2026-12-08: Buying repository PR #2 now includes a two-second FULL-option-quote paper monitor, persisted high-water trailing stops, target ratchets, confirmed 5m+1m reversal exits, bid-based simulated exits and UNMONITORED safeguards. Buying CI passed 194 tests at head `b1b8d1e4d3472befed71c11aee8a313ee5b867b5`. PR remains draft; monitor runs only while the Streamlit browser session, app and shared feed are active.
- 2026-12-08: Selling repository PR #2 now includes a read-only FULL-quote adapter, atomic spread/condor monitoring, configurable 2x-credit stop (capped at 90% of widest wing), 50% credit-capture target, 15:15 intraday exit and 5-DTE positional exit. Legacy trade style migrates to UNKNOWN rather than being guessed. Selling CI passed 122 tests at head `01ab69b4d3cc079a6b25b10ce08015972d72a68c`. PR remains draft; monitor runs in a visible two-second fragment while the browser/app/feed are active.
- 2026-12-08: Defined-risk selling ledger now caps simulated slippage-adjusted close debit at the widest defined wing and rejects materially inconsistent raw exit quotes. No partial leg exits are recorded.
- 2026-12-08: Trading OS v12 CI passed on PR #16 head `83be2abe3aee4d7026fef81ef2967395df059f63`. The local scheduled task has not been installed, live Angel One candle data has not been validated, and no local Windows files/apps have been changed by this work.
- Remaining cross-project acceptance work: complete independent monitor/background-worker behavior if monitoring must continue after browser closure; verify live quotes and candle quality during market hours; merge the two options-workspace bridge PRs only after final CI; complete chart handoff and end-to-end risk/ledger acceptance; then prepare one consolidated PowerShell update/validation/launch instruction.

- 2026-12-08 (Project Series Chat 39): User requested continuity across the numbered project chats. Continue recording durable requirements, decisions, implementation milestones, CI results, outstanding acceptance work and next actions in this file. User asked to be notified when the consolidated PowerShell implementation/validation/launch instructions are ready; do not send intermediate commands. Current planning estimate communicated: 5–8 working days, target 13–16 December 2026, subject to successful implementation and acceptance checks. Do not describe remote CI as proof of local Windows/market-hours validation.

## Recovered requirements from earlier project-series chats — 2026-12-08 (Chat 39 review)
These items were recovered from earlier ChatGPT project conversations and must be checked against the canonical requirements and code before final acceptance.

- Equity Radar must work off-hours, weekends and holidays using the latest completed data; clearly label data date/freshness and never present old data as live. Coverage target: 751 Total Market constituents and all 100 NIFTY 100 names; incomplete coverage must be disclosed and must not qualify a shortlist. Earlier mapped count was 745 with six unavailable/unmapped.
- User requested a market-confluence/research view combining price/volume, India VIX regime, futures price/OI, options OI/PCR and FII/DII cash/derivatives. Output states: BULLISH, BEARISH, MIXED or INSUFFICIENT. This is research confirmation, never an automatic entry trigger. Missing/stale components must produce INSUFFICIENT, not fabricated values.
- Options positioning analytics should distinguish long build-up, short build-up, long unwinding and short covering using price/OI changes; include option-chain change in OI, PCR and strike concentration/writing pressure, with futures confirmation. First snapshot is a baseline; subsequent comparable same-index/expiry snapshots are needed to calculate OI change. FII/DII data must be dated and include available cash/derivatives participant information; freshness and source limitations must be visible.
- The shared read-only Angel One SNAP_QUOTE WebSocket was previously designed to cover 749 instruments: 745 mapped equities plus NIFTY, BANK NIFTY, SENSEX and India VIX. Equity Scanner owns the connection; Buying/Selling consume shared snapshots and can request manual REST option-chain snapshots. Strategy engines, risk controls, dashboards and ledgers remain independent. Feed should connect on demand outside market hours, reconnect safely, and display waiting/stale states; smooth independent panel refresh should avoid whole-page blinking. Combined live-market runtime still requires verification.
- Preserve existing equity-stock scanner schedules (10:00 and 10:30 IST) and its Telegram alert configuration ONLY. Telegram alerts are for stock/equity scanner signals; do not send Telegram alerts for index-options buying or selling. Options buying/selling use their own dashboards and paper ledgers, without Telegram alerting unless the user explicitly changes this requirement. GitHub Actions secrets were reported already configured for the equity scanner. Do not expose or request secret values.
- User explicitly said no automated paper positions/orders: paper entry must require explicit user approval. Once approved, monitoring and simulated exit management can proceed automatically. The user's separate real-broker execution remains manual and outside this platform.
- Earlier OI/FII/DII implementation claims were reported in prior chats (Trading OS 0cee2e1, Buying cc02f36, Selling 0d277ee), but one local Selling validation run reported 14 failures caused by older backup fixtures missing volume. Treat the feature as requiring present-branch verification and end-to-end acceptance; do not assume those historical test claims prove the current local installation.
- Current review action: reconcile these recovered requirements with docs/CONSOLIDATED_ENGINE_REQUIREMENTS.md, inspect current branch implementations and tests, then add missing acceptance tests. Do not mark any recovered feature complete solely because an earlier assistant said it was implemented.

- 2026-12-08 (Chat 39 clarification): User explicitly corrected Telegram scope: Telegram notifications apply to stock/equity scanning ONLY, not options buying or options selling. This supersedes any broader interpretation of Telegram alert configuration.

## Chart layout decision — 2026-12-08 (Chat 39)
- User preference: chart must look neat, simple and uncluttered. Do not overload it with indicators, panels or simultaneous charts.
- Keep the five core market-structure timeframes (1D, 4H, 1H, 15m, 5m) as the analytical foundation. Add an optional 1-minute view in the same chart workspace for finer entry timing; it is supplementary and must never replace or override the five-timeframe structure analysis.
- Preferred layout: one large primary chart with a simple timeframe selector; a compact six-timeframe structure/confluence summary; only a small, curated set of visible overlays/panes by default. Advanced indicators and options context should be available on demand/collapsible rather than all shown at once.
- Avoid a mandatory six- or seven-chart grid. Keep stock scanner, options buying and options selling workspaces logically separate while reusing a consistent clean chart design.
- Any chart handoff/overlay automation remains subject to verified broker chart capabilities. The Trading OS canonical market map and analysis must remain available independently of chart UI.

## Chat 37 main price-chart specification recovered — 2026-12-08
The user's reference to Chat 37 means the full technical-structure overlays belong ON the main price chart (not merely in a side panel or optional indicators list). Preserve these elements in a neat, legible, selectively layered chart:
- Daily CPR: TC, BC and central pivot; strong support/resistance blocks; current S/R pivot zones and role-reversal zones.
- Bullish and bearish ascending/descending parallel channels.
- Trendlines and clearly marked price-reaction points/areas.
- Range/consolidation structures.
- Dynamic EMA support/resistance.
- Fibonacci retracements and extensions from valid swing anchors.
- ATH/ATL only when reliable historical data supports them; previous week high/low (PWH/PWL) and previous day high/low (PDH/PDL).
- Breakout and retest markings; optional Elliott Wave labels, not forced when wave structure is ambiguous.
- Multi-timeframe analysis remains Daily, 4H, 1H, 20m, 15m and 5m; optional 1m is for entry timing only and cannot override the six-timeframe structure.
- Keep visual design clean/simple: avoid clutter by using clear line styles, restrained colours, labels that do not overlap, and sensible visibility controls. These are main-chart price/structure overlays, not a demand to show every oscillator simultaneously.
- This Chat 37 specification supersedes the simplified illustrative mock-up in Chat 39 that showed only EMA 20/50, volume and RSI as the main design. Those can remain compact supplementary indicators, but must not displace the requested main-chart structure overlays.

- 2026-12-09 (Chat 39 continuation): Recovered Chat 37 reference via prior conversation context: the user's intended main chart is based on the Gold Spot/US Dollar technical-structure visual, with shaded support/resistance and pivot/range zones, bullish/bearish channels, dynamic EMA support/resistance, reaction arrows/markers, Fibonacci and PWL labels. Formalized this in the canonical consolidated requirements. User prefers a neat/simple screen: one dominant price chart, simple timeframe selector, compact six-timeframe structure summary, optional 1m view for entry timing only; no mandatory multi-chart grid or cluttered oscillator stack.
- 2026-12-09 chart implementation gap review: current Plotly diagnostic renderer supports candles, fixed S/R shaded rectangles, CPR, PDH/PDL/PWH/PWL, trendline candidates/confirmed lines, channel boundaries, Fibonacci retracements, swing-point markers and optional EMA columns. Current map engine does NOT yet calculate range/consolidation zones, confirmed support/resistance role-reversal states, reaction/breakout/retest markers, dynamic EMA support/resistance, Fibonacci extensions, or ATH/ATL. The current renderer does not yet draw these missing layers. Do not mark the Chat 37 chart complete. The primary broker-chart handoff/Pine overlay feasibility also remains unverified; keep Trading OS as canonical calculation/storage layer and avoid assuming arbitrary external drawing injection is supported.

- 2026-12-09 (Chat 39): User explicitly confirmed Elliott Wave must be included in the chart. It is a selectable optional overlay on the main price chart, with readable wave labels and alternate/unclear counts when structure is ambiguous; never force a speculative count or use Elliott Wave alone to justify a high-confidence signal.


## 2026-12-09 (Project Series Chat 40 continuation)
- Verified PR #16 current branch remains OPEN/DRAFT; no merge. Current code head: `4bc051574631eb57b132c20905bf5f8df57f9e1d`.
- Verified the 20-minute derived-candle resampling bug: `offset="15min"` anchored buckets at 00:15 instead of the 09:15 NSE/BSE session open. Corrected the adapter to use the session-open anchor (09:15 IST), retaining per-session resampling, and added a two-session regression test.
- Added Fibonacci extension levels 1.272, 1.618 and 2.0 only when a valid, ordered opposite swing pair exists. The Plotly diagnostic renderer supports these as an opt-in layer; default view remains uncluttered. Default EMA overlays are EMA20/EMA50.
- Added tests for Fibonacci extension arithmetic and optional chart visibility. A first CI attempt ran against the earlier commit before the updated chart test was included and failed on the old EMA_9 expectation; the corrected current head CI passed.
- Current PR #16 CI at head `4bc051574631eb57b132c20905bf5f8df57f9e1d`: quality workflow PASS (178 tests, 9 warnings, compile pass); tests workflow PASS (176 tests, syntax/compile pass). The differing counts reflect the two workflows' separate test commands/collection scopes. No live broker data or Windows-local validation is implied.
- Confirmed repository contains `tools/generate_preopen_market_maps.py` and `tools/install_preopen_market_map_task.ps1`. The installer creates a weekday 08:35 IST task for the current interactive Windows user and requires the PC/user session to be available; it is NOT installed on the user's PC yet. Runner skips weekends, holidays, special-hours sessions and late starts; resolves spot tokens from the Angel One instrument master; uses read-only login; logs outcomes locally; reports broker order placement DISABLED.
- Remaining chart implementation gaps: consolidation/range structures, S/R role reversal, reaction arrows, breakout/retest markers, reliable ATH/ATL and conservative optional Elliott Wave counts with alternate/unclear states. Main broker TradingView chart integration/overlay handoff remains unverified. EMA5/20/50 and Fibonacci extension support do not complete the full Chat 37 chart specification.
- Do not send PowerShell commands yet. Wait until code, CI and cross-project acceptance are complete, then give the user one consolidated update/validation/launch procedure. Do not claim GitHub commits changed the local Windows checkout.


- 2026-12-09 (Chat 40 follow-on): Added a conservative multi-timeframe consolidation-range detector to the daily map. It scans completed-bar windows, merges overlapping compressed ranges only when the merged range remains within the threshold, and labels output `CONSOLIDATION_CANDIDATE` with an explicit note that it is not a breakout signal. The diagnostic chart renders these as subtle shaded regions. Added detector and chart regression tests. CI for current code head `3dc6c4384db6473b450309d0cce28aef0662d6ac` is queued/running; do not claim this follow-on feature passed CI until both workflows complete successfully.


- 2026-12-09 (Chat 40 user refinement): User authorized dropping the 20-minute timeframe if it complicates the pipeline. Decision: remove 20m from the required analytical timeframes and pre-open completeness gate. Core timeframes are now Daily, 4H, 1H, 15m and 5m; optional 1m remains supplementary entry timing only. Simplify Angel One history adapter by removing the derived 20m aggregation and its tests. Main chart EMA overlays should be EMA 5, EMA 20 and EMA 50. This supersedes earlier six-timeframe/20m references in the chart specification. Changes committed to PR #16; CI pending at time of this entry.


- 2026-12-09 (Chat 40 implementation of timeframe simplification): Removed the derived 20-minute candle aggregation from `market_structure/history.py` and removed its stale source/quality assertions from history tests. Pre-open service already requires only `1d, 4h, 1h, 15m, 5m`. Confirmed the Plotly renderer default EMA overlays are `EMA_5`, `EMA_20`, `EMA_50`, with regression coverage. The 4-hour resampling remains derived from 1-hour bars and session-aligned. User-approved structure timeframes: Daily, 4H, 1H, 15m and 5m; optional 1m for entry timing only. CI must be rechecked on the latest commit before calling this complete.


- 2026-12-09 (Chat 40 follow-on validation): Latest CI at head `01bf046e25b6d8632a110338da592de7df533b5d` failed in both workflows during `compileall` because `tests/test_market_structure_chart.py` contained literal backslash-n text after EMA_5 and EMA_5 assertions. This is a test-file syntax defect introduced during the EMA 5/20/50 update, not a market-data failure. Corrected the escaped sequences to real line breaks in commit `959f27e5315dec78cd955303fe0ab0aa86d57381`; new CI must complete before validation is claimed. Updated PR #16 summary to remove stale 20m references and reflect the five core timeframes and EMA 5/20/50. PR remains OPEN/DRAFT; local Windows checkout and scheduled task remain untouched.


- 2026-12-09 (Chat 40 follow-on, latest validated head): Removed obsolete 20m timeframe labels from the structure engine's trendline/channel iteration. Plotly diagnostic renderer now computes missing EMA 5/20/50 directly from validated Close values using `ewm(adjust=False, min_periods=span)`; supplied EMA columns remain authoritative and warm-up values are not plotted. Added a regression test for all three overlays and EMA50 warm-up behavior. Corrected chart-test escaped line breaks. CI passed at head `4dcdcc68d7d682077db21f4e61535a2720c23d83`: Trading OS quality workflow PASS, 179 tests, 9 warnings; Trading OS v12 Tests workflow PASS, 177 tests. The two workflows intentionally use different test scopes. This is GitHub CI only; it does not verify live Angel One data or the local Windows checkout. PR #16 remains OPEN/DRAFT.


- 2026-12-09 (Chat 41 continuation): Verified both GitHub Actions workflows for PR #16 head `f8169c7714055bf2171b909d74a58dd94f4afbcd` completed successfully: quality workflow run `48215321133` PASS and test workflow run `48215321065` PASS. This head includes the first-completed-bar-after-zone-touch breakout regression test and bounded-history extremes safeguard (ATH/ATL remain null with `INSUFFICIENT_HISTORY` when listing-to-date history is unavailable). PR #16 remains OPEN/DRAFT and unmerged. This is remote CI only; no local Windows, Task Scheduler installation, live broker candle, or market-hours validation is implied.


- 2026-12-09 (Chat 41 Elliott Wave milestone): Added `market_structure/elliott.py`, a deterministic optional Elliott impulse-candidate analyser for Daily/4H/1H only. It uses confirmed swing pivots, stores each pivot's right-side confirmation timestamp, validates wave 2 origin, wave 3 extension/non-shortest rule and standard wave 4 non-overlap, retains up to two recent rule-valid alternate sequences, and returns `UNCLEAR` when no complete defensible sequence exists. It is explicitly not a forecast or trade signal.
- Added an opt-in Elliott label layer to the Plotly diagnostic renderer (`show_elliott_wave=False` by default), with wave labels and pivot-confirmation times in hover details. This is not yet integrated into the broker's native chart or a user-facing final chart workspace; do not claim automatic broker-chart drawing injection.
- First CI attempt caught that the new pivot `confirmation_time` values were still pandas Timestamp objects in the persisted map. Corrected the map serializer to convert both pivot and confirmation timestamps to ISO-8601 strings before storage.
- Current head `6815384693e0fdbff0c5007b686634a6744d8e8b`: both GitHub Actions workflows PASS. Quality checks: 193 passed, 9 warnings, compileall passed. Test workflow: 191 tests passed, compileall passed. Elliott tests cover bullish/bearish counts, wave-rule rejection, missing confirmation data, alternates, timeframe restriction and opt-in chart labels. This is remote CI only, not local Windows or live-market validation. PR #16 remains OPEN/DRAFT.


- 2026-12-09 (Chat 41 historical-adapter hardening): The Angel One history client now requires a verified instrument-master token-to-underlying map and rejects a token whose resolved label does not match the requested index. The pre-open runner passes the mapping produced from the official instrument master; unit tests now verify wrong-underlying token rejection. This closes the earlier review gap where numeric token shape and exchange were checked but the token's actual instrument identity was not.
- Current code head `1a306fbfc0572a46c614992d83610f272d96402e`: both GitHub Actions workflows PASS. Quality checks: 193 passed, 9 warnings, compileall passed. Test workflow: 191 passed, compileall passed. The passing test workflow includes the instrument-master token identity checks and the Elliott Wave regression suite. PR #16 remains OPEN/DRAFT. Remote CI does not prove local Windows setup, Task Scheduler installation, live candle accuracy, or live market-hours operation.


- 2026-12-09 (Chat 41 stale-history safeguard): Historical adapter now resolves the immediately preceding exchange session through the exchange calendar (including weekends/holidays) and verifies that each native timeframe's latest available candle is dated to that session. If the cached/fetched history does not reach that session, it raises an explicit stale-history error; it does not silently persist a map from old data. Cache refresh decisions now compare against the expected previous trading session rather than the previous calendar day. Added a regression test for stale history rejection.
- Latest tested code head `128f42cf26da4308edc31808895f94a65bdc767a`: both GitHub Actions workflows PASS. Quality checks: 195 passed, 9 warnings, compileall passed. Test workflow: 193 passed, compileall passed. This head includes instrument-master token identity validation, previous-session freshness checks and Elliott same-candle pivot ambiguity rejection. PR #16 remains OPEN/DRAFT. No local Windows, scheduled-task or live-market validation is implied.


- 2026-12-09 (Chat 41 reaction-marker layer): Added a conservative completed-candle zone-reaction detector. It marks the latest candle per zone/timeframe only when price trades into a support/resistance zone and closes back outside it; outputs are explicitly `REACTION_CANDIDATE`, never entry signals. The diagnostic chart now renders opt-in-context arrow markers with zone/close hover details. Added bullish-support and bearish-resistance detector tests plus chart-renderer regression coverage.
- Latest tested code head `c4806ad15a455fb4f3cb9f3096ce69520337d05c`: both GitHub Actions workflows PASS. Quality checks: 197 passed, 9 warnings, compileall passed. Test workflow: 195 passed, compileall passed. This includes the stale-history fail-closed guard, instrument-master token identity validation, Elliott ambiguity safeguards, and reaction-marker detector/chart tests. PR #16 remains OPEN/DRAFT; broker chart injection and user-facing final chart integration remain unverified.


- 2026-12-09 (Chat 41 trendline validation): Trendline candidates are now checked against all completed candle closes from the first anchor onward. A support line is marked `INVALIDATED` if a completed close breaks below its projected boundary; resistance is invalidated by a completed close above. Three-touch status is retained only when no close violation exists. Invalidated lines are visually distinct (dotted) in the diagnostic chart, and invalidated boundaries cannot qualify a parallel channel. Added regression tests for valid three-touch support and post-anchor close invalidation.
- Latest tested code head `7180de054e847d46bbc8b343c45a3116cd15e346`: both GitHub Actions workflows PASS. Quality checks: 201 passed, 9 warnings, compileall passed. Test workflow: 199 passed, compileall passed. This includes stale-history/token validation, Elliott candidate/ambiguity checks, zone reaction markers, and trendline invalidation. PR #16 remains OPEN/DRAFT.


- 2026-12-09 (Chat 41 pre-open cutoff hardening): The map service now checks actual IST time after history retrieval and again immediately before persistence; a late/incomplete run cannot create a locked map at or after 09:15. The map's `generated_at_ist` is set to the actual finalization time rather than the task's start timestamp. Added tests for late history completion, calculation crossing the cutoff, no persistence on failure, and finalization timestamp correctness.
- Latest PR #16 head `1ddab365977cdc531ec65834c0a6544d1bab90d9`: both GitHub Actions workflows PASS. Quality checks: 204 passed, 9 warnings, compileall passed. Test workflow: 202 passed, compileall passed. This includes the new pre-open cutoff/finalization checks alongside the previously validated market-structure safeguards. PR #16 remains OPEN/DRAFT. Local Windows scheduled-task installation and live-market data verification remain outstanding.


- 2026-12-09 (Chat 41 zone-state integration): Daily map zones now directly expose the strongest-timeframe role-reversal state, current role, role-change timeframe/time, reaction count and latest reaction timestamp. Confirmed reversals change the zone status to `ROLE_REVERSED` and update its current role; unconfirmed breaks remain `BREAKOUT_AWAITING_RETEST` and preserve the original role. The diagnostic chart now labels the role transition and recolours the zone to its confirmed current role. Added engine and chart regression tests.
- Latest code head `6811d9a55ecf8f7f2aa6981aec98a12c190702f3`: both GitHub Actions workflows PASS. Quality checks: 207 passed, 9 warnings, compileall passed. Test workflow: 205 passed, compileall passed. PR #16 remains OPEN/DRAFT. Zone state is now explicit in the persisted map; final user-facing chart integration and broker-chart overlay injection remain unverified.


- 2026-12-09 (Chat 41 cross-project paper-monitor workers): Buying PR #2 now includes an independent read-only monitor worker that polls FULL option quotes, refreshes completed 1m/5m index candles for reversal checks, and runs only against already-open approved buying ledger trades. Selling PR #2 includes an independent read-only worker for approved open spreads/condors. Both include current-user Task Scheduler install/uninstall scripts, require the Trading OS shared Angel One feed, mark unavailable/stale data UNMONITORED, reconnect the read-only client after FULL quote refresh failures, and never create entries or call broker order APIs.
- Buying worker CI at `6c5b0cd87c9697ef97489abd1e8378b9c637c0ff`: 200 tests passed and compile passed. Selling worker CI at `5bfca1ccf9ef9c8dc67e5de78ed3bc8d6c9853e9`: 129 tests passed and compile passed. Both PRs remain OPEN/DRAFT; Task Scheduler tasks have NOT been installed on the user's Windows PC. The workers require the shared feed process and local credentials in each repository's ignored `.env`.


- 2026-12-09 (optional Elliott Control Centre integration): the read-only market-map consumer now exposes the persisted `elliott_wave` section, and the Control Centre has a default-off checkbox for the optional Daily/4H/1H Elliott research panel. It displays rule-validated candidate/alternate labels and confirmation-through timestamps; missing maps and timeframes remain unavailable/UNCLEAR. Consumer regression coverage confirms this data is exposed without modifying the immutable map. Updated the consumer test fixture to remove the obsolete 20m timeframe.
- Trading OS PR #16 head `a55acfc3042dd20002931a4f0694474887d98dd9`: both GitHub Actions workflows PASS. Quality workflow: 207 passed, 9 warnings, compile passed; test workflow: 205 passed, syntax/compile passed. This validates the optional Elliott consumer/panel integration in CI only; local Windows rendering and live market data remain unverified.


- Elliott pivot-validation hardening (2026-12-09): candidate pivots must now have timezone-aware timestamps, with confirmation strictly later than the pivot. Pivots representing the same absolute instant are treated as ambiguous even when expressed with different UTC offsets. Candidate ordering and the final confirmation-through timestamp use parsed instants rather than lexicographic timestamp strings. Added regression tests for premature confirmation, naive timestamps and same-instant/different-offset pivots.
- Latest Trading OS PR #16 head `5b356e422db449e10131fc4ecba2af76a66b065f`: both workflows PASS. Quality: 210 passed, 9 warnings, compile passed; test workflow: 208 tests passed, syntax/compile passed.


- 2026-12-09 (derived 4-hour candle integrity): review of the session-aligned 4H adapter found that a resample bucket could be emitted even when one or more of its four hourly source candles were missing. The adapter now accepts a derived 4H candle only when all four exact session-aligned hourly timestamps are present; incomplete buckets are discarded. Added a regression test for a missing hourly source candle. Code/test head `e2d0d01ced0790250ba49095e6f49537eb1e9cb8` passed both GitHub Actions workflows: quality checks 211 passed, 9 warnings, compile passed; test workflow 209 passed, syntax/compile passed. Documentation-only continuity update is at `85c50275d7c60ed4b759cd923634ccdfbb63c15d`. Live SmartAPI candle behaviour and Windows validation remain outstanding.


- 2026-12-09 (prior-session history completeness): freshness now requires more than a latest-date match. The adapter verifies that the previous exchange session was a regular session and that 1H, 15m and 5m data contain the exact final completed candle timestamps (14:15, 15:15 and 15:25 IST respectively); the derived 4H frame must contain its complete 09:15-13:15 session-aligned candle. Partial prior-session caches fail closed. Added realistic full-session fixtures and a regression test for a missing final 5m candle. Code/test head `401acd71c9dcd1f867d6c63a61e276a1c1d363d5`: quality workflow PASS, 212 passed, 9 warnings, compile passed; test workflow PASS, 210 tests, syntax/compile passed. Live SmartAPI data and Windows validation remain outstanding.
