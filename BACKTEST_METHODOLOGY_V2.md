# Backtest Methodology V2 (Phase 6.2 Audited Specification)

> **Scope:** NSE Cash Equity Intraday (Long-Only, Zero Leverage)  
> **Engine:** `EventDrivenBacktester` ([simulator.py](file:///c:/Users/Manas/OneDrive/Documents/trading/src/nse_assistant/backtest/simulator.py)) + Unified Live `PositionSizer` ([sizing.py](file:///c:/Users/Manas/OneDrive/Documents/trading/src/nse_assistant/risk/sizing.py))  
> **Policy:** Phase 6.2 Engineering & Validation Baseline (Frozen Strategy Rules; Real-Money Execution Disabled)

---

## 1. Explicit Candle Completion-Time Semantics (Zero Look-Ahead)

* Upstox `HistoryV3Api` stores every historical bar keyed by its **opening timestamp** `ts_ist` (`Asia/Kolkata`).
* Storage preserves raw historical `ts_ist` unchanged, while `CandleBar.completed_at_ist` defines availability as:
  * **`1m`:** `ts_ist + 1 minute`
  * **`5m`:** `ts_ist + 5 minutes`
  * **`15m`:** `ts_ist + 15 minutes`
* During replay at simulation clock `ts`:
  1. Open position exits are evaluated strictly on execution bars whose `completed_at_ist == ts`.
  2. `AnalysisPipeline.process_completed_bars()` receives **only** `is_complete=True` bars whose `completed_at_ist == ts`, sorted deterministically by `(timeframe.minutes, instrument_key, ts_ist)` (`1m` -> `5m` -> `15m`). Higher-timeframe bars (`5m`, `15m`) cannot influence indicators, market context, rankings, or strategy proposals at `T+1..T+4` or `T+1..T+14`.
  3. Pending entry candidates execute strictly on `1m` bars **opening** at `ts` (at or after signal completion). Missing candles never generate artificial bars, and incomplete bars are ignored.

---

## 2. Unified Cost-Aware Position Sizing & Capital Accounting

* `EventDrivenBacktester` delegates every entry sizing calculation directly to live `PositionSizer.calculate_size()`:
  1. Computes current equity (`available_capital + sum(open_capital_allocated)`) and per-trade risk budget (`risk_per_trade_pct`, `1.0%` default).
  2. Determines `eff_entry` including entry slippage (`0.05%`) and half-spread (`0.025%`), and models `est_fill_exit_at_sl` including exit slippage (`0.05%`) and half-spread (`0.025%`).
  3. Refines whole-share `qty` downward via `NSECostModel.calculate_round_trip(..., friction_included_in_prices=True)` until **both**:
     * `planned_loss_with_costs <= risk_budget_inr`
     * `qty * eff_entry + buy_brokerage + stamp_duty <= available_capital_inr`
  4. Rejects trades where `qty == 0` (`signals_skipped_capital`), enforces `max_simultaneous_positions=3`, zero leverage, and zero double allocation.
  5. Gap-through-stop-loss fills (`bar.open <= stop_loss` -> `STOP_LOSS_GAP`) remain un-capped and fully visible in realized losses.

---

## 3. Execution, Delay & Indian Cost Model (`NSECostModel`)

* **Reaction Delay (`5s` default):** Delayed entry reference modeled as `bar.open + 0.5 * (bar.high - bar.open) * min(delay / 60, 1.0)`.
* **Friction (`0.05%` slippage + `0.025%` half-spread per side):** Reflected once in entry/exit fill prices (`friction_included_in_prices=True` so statutory calculations never double-deduct slippage/spread).
* **Statutory & Brokerage Schedule (`effective_from = 2024-10-01`):**
  * Brokerage: `min(₹20.00, 0.1% × order_value)` per executed leg (`Buy` & `Sell`)
  * STT: `0.025%` on Sell value, rounded to 2 decimals per trade
  * NSE Exchange Transaction Fee: `0.00322%` on total turnover
  * SEBI Turnover Fee: `0.0001%` (`₹10/crore`) on total turnover
  * IPFT: `0.0001%` (`₹10/crore`) on total turnover
  * Stamp Duty: `0.003%` on Buy value, rounded to 2 decimals per trade
  * GST: `18%` on `Brokerage + Exchange Txn + SEBI + IPFT`
  * *(Contract-note rounding note: `NSECostModel` applies trade-level `round(..., 2)` on STT & Stamp Duty rather than end-of-day whole-rupee contract-note rounding; this is conservative on small trades and deterministic per order.)*

---

## 4. Trading-Day-Aligned Splits & Nifty 50 Index Context

* `chronological_split()` partitions the corpus strictly along `Asia/Kolkata` calendar trading dates (`60%` Train / `20%` Validation / `20%` untouched Holdout), guaranteeing **zero** trading session is split across datasets and all 50 equities + `NSE_INDEX|Nifty 50` share identical calendar dates.
* `NSE_INDEX|Nifty 50` candles are ingested directly alongside equity candles in `EventDrivenBacktester` so `MarketContextEngine` operates with `nifty_data_verified=True` whenever 5m index snapshots are warmed up (and explicitly `nifty_direction="UNAVAILABLE"` if missing/stale).
* **Survivorship Bias Label:** `CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT` (current 50 Nifty 50 constituents evaluated over the prior 12 months).
