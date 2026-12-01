# Phase 2 — Technical Analysis, Strategy Engine & Opportunity Detection

> **Date:** 2026-11-27  
> **Status:** COMPLETE (Offline/Mocked Verified; Live Upstox Connectivity **BLOCKED** pending user credentials)  
> **Foundation:** Phase 1 (`PHASE1.md`) preserved; all 19 Phase 1 + Phase 2 tests passing

---

## 1. Implementation Details

| Component | Path | Responsibility |
| :--- | :--- | :--- |
| **Technical Analysis Engine** | `src/nse_assistant/analysis/indicators.py` | TA-Lib (`RSI`, `MACD`, `EMA`, `SMA`, `ATR`, `ADX`, `BBANDS`, `ROC`, all 61 `CDL*` patterns with filtering), intraday session-anchored VWAP, relative volume/spikes, S&R, breakouts/breakdowns, warm-up guards, and per-bar snapshot caching |
| **Market Context Engine** | `src/nse_assistant/analysis/context.py` | Nifty 50 direction/momentum (explicitly marked `UNAVAILABLE` when index feed is missing), sector strength, stock relative strength, market regime (`TRENDING_BULLISH`, `TRENDING_BEARISH`, `RANGING`, `HIGH_VOLATILITY`, `UNKNOWN`), and 1m/5m/15m MTF alignment |
| **Modular Strategy Engine** | `src/nse_assistant/strategies/*.py` | Independent `Strategy` protocol + 4 configurable unvalidated hypotheses (`trend_pullback`, `volume_breakout`, `opening_range_breakout`, `vwap_mean_reversion`) |
| **Opportunity Ranker** | `src/nse_assistant/analysis/ranker.py` | Transparent linear priority scoring (explicitly *not* a statistical probability), stale-feed blocking, and zero-opportunity return when conditions are unsuitable |
| **Signal Lifecycle FSM** | `src/nse_assistant/analysis/lifecycle.py` | Deterministic `DETECTED` $\rightarrow$ `AWAITING_CONFIRMATION` $\rightarrow$ `QUALIFIED` $\rightarrow$ (`INVALIDATED` \| `EXPIRED`) state machine with duplicate & cooldown suppression |
| **Analysis Pipeline** | `src/nse_assistant/analysis/pipeline.py` & `engine.py` | Incremental evaluation on completed bars wired into `MarketMonitorEngine` and terminal monitor |

---

## 2. Strategy Definitions (Unvalidated Hypotheses)

All 4 strategies require `is_complete=True` candles and are **unvalidated hypotheses** pending Phase 4 walk-forward backtesting:

| Strategy ID | Suitable Regimes | Entry Logic | Invalidation & Stop-Loss | Target Calculation |
| :--- | :--- | :--- | :--- | :--- |
| `trend_pullback` | `TRENDING_BULLISH`, `TRENDING_BEARISH` | 5m `ADX >= 20`, price within `0.75 * ATR` of `EMA20` with `EMA20 > EMA50` (or `<`) and RSI reset (`40–58` long / `42–60` short) | `1.5 * ATR` SL; invalidated on EMA50 breach | `2.0x` risk |
| `volume_breakout` | `TRENDING_*`, `HIGH_VOLATILITY` | 5m close above prior 20-bar resistance (or below support) with `relative_volume >= 1.5` | Breakout level reclaim or `1.2 * ATR` SL | `2.0x` risk |
| `opening_range_breakout` | `TRENDING_*`, `HIGH_VOLATILITY` | After `09:30 IST`, 1m close breaks `09:15–09:30` high/low with `relative_volume >= 1.2` | ORB boundary reclaim or `1.5 * ATR` SL | `1.8x` risk |
| `vwap_mean_reversion` | `RANGING` | 5m `ADX <= 22`, price stretched `>= 1.5 * ATR` from VWAP with RSI extreme (`<= 32` or `>= 68`) | `1.2 * ATR` SL or ADX trend acceleration | Intraday VWAP |

---

## 3. Test Evidence (`uv run pytest -v`)

All **19 tests** (10 Phase 1 regression + 9 Phase 2 tests) passed in **`8.78s`**:

* `tests/test_indicators_and_context.py::test_indicators_match_talib_reference_and_vwap` — Verified against `talib.RSI`, `talib.EMA`, `talib.ATR`, exact VWAP math, and all 61 `CDL*` pattern functions.
* `tests/test_indicators_and_context.py::test_incomplete_bar_rejected_and_insufficient_warmup_handled` — Verified `ValueError` on `is_complete=False` and `None` / `is_warmed_up=False` on insufficient bars.
* `tests/test_indicators_and_context.py::test_market_context_distinguishes_missing_nifty_and_regimes` — Verified `nifty_data_verified=False` / `UNAVAILABLE` when Nifty 50 index bars are absent.
* `tests/test_strategies_and_ranking.py::test_trend_pullback_bullish_and_bearish` — Verified long & short setups.
* `tests/test_strategies_and_ranking.py::test_volume_breakout_and_opening_range_and_vwap_mean_reversion` — Verified breakout, ORB, and ranging VWAP mean-reversion independently.
* `tests/test_strategies_and_ranking.py::test_ranker_blocks_stale_and_returns_empty_when_unsuitable` — Verified `DataFreshness.STALE` returns `[]`.
* `tests/test_lifecycle_and_pipeline.py::test_signal_lifecycle_dedup_invalidation_and_expiry` — Verified `AWAITING_CONFIRMATION` $\rightarrow$ `QUALIFIED` $\rightarrow$ `INVALIDATED`, duplicate suppression, cooldown, and `EXPIRED`.
* `tests/test_lifecycle_and_pipeline.py::test_no_lookahead_bias_on_historical_preload` — Verified bar $k$ indicators are identical with or without future bars $> k$.
* `tests/test_lifecycle_and_pipeline.py::test_phase2_50_stocks_full_replay_pipeline` — Verified 50-stock, 60-minute replay (`12,000` ticks).

---

## 4. Performance Measurements (50 Stocks × 3 Timeframes, 60-Min Replay)

Measured via `uv run nse-assistant --mode replay --replay-minutes 60 --replay-speed 0.0` (`12,000` ticks, `3,650` completed bars):
* **Process Memory RSS:** `121.9 MB`
* **Average Tick Latency:** `0.689 ms`
* **Analysis Pipeline Latency (50 stocks):** `2.08 ms`
* **Throughput:** `1,410.4 ticks/s`
* **Qualified Opportunities on Sine-Wave Replay:** `0` (correctly returned zero opportunities when synthetic data did not satisfy strategy criteria)

---

## 5. Assumptions, Limitations & Remaining Blockers

1. **Unvalidated Hypotheses:** No strategy parameters have been backtested or walk-forward validated yet (scheduled for Phase 4).
2. **No Position Sizing / Capital / Risk Limits Yet:** Budget-aware sizing, max daily loss, and Telegram alerts belong to Phase 3.
3. **Live Upstox Connectivity (BLOCKED):** Live OAuth login, live Nifty 50 index feed (`NSE_INDEX|Nifty 50`), and live 50-stock WebSocket streaming remain **BLOCKED** pending Upstox API credentials in `.env`.
