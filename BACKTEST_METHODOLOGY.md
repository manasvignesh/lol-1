# Backtest Methodology

> **Scope:** NSE Cash Equity Intraday (Long-Only, Zero Leverage)  
> **Engine:** `src/nse_assistant/backtest/simulator.py` (`EventDrivenBacktester`)

---

## 1. Chronological Replay & Zero Look-Ahead Guarantee
* Completed OHLCV bars (`1m`, `5m`, `15m`) are grouped by `ts_ist` and replayed strictly in ascending chronological order.
* Signals generated at bar $t$ are queued into `pending_entries` and can only fill on bar $t + 1$ or later.
* Indicator calculations (`TechnicalAnalyzer`), S&R lookbacks, and relative volume averages exclude the current bar from historical baselines.

## 2. Execution, Delay, Slippage & Spread Modeling
* **Manual Reaction Delay (`1, 5, 15, 30, 60` seconds):** Modeled conservatively as adverse drift from `bar.open` proportional to `(delay_sec / 60.0) * 0.5 * (bar.high - bar.open)`.
* **Slippage & Spread:** Configurable entry/exit slippage (`0.05%` default) plus conservative half-spread (`0.025%` default) when L1/L30 quote data is unavailable.
* **OHLCV-Only Limitations:** Sub-minute intrabar path ordering is unobservable in 1m OHLCV bars; therefore:
  * **Ambiguous Candles** (both `low <= stop_loss` and `high >= target` in the same bar) are resolved conservatively as **Stop-Loss hit first** (`STOP_LOSS_AMBIGUOUS`).
  * **Gap Through Stop-Loss** (`bar.open <= stop_loss`) fills at `bar.open` minus exit slippage/spread (`STOP_LOSS_GAP`), not at the idealized SL price.
* **Mandatory EOD Closure:** Open positions are force-closed at `15:20 IST` (`EOD_CLOSE`).

## 3. Capital & Position Accounting
* Cash-equity long-only (`no leverage`): `qty = min(risk_budget // risk_per_share, available_capital // entry_price)`.
* Capital is reserved on entry and released (plus `net_pnl`) on exit; capital is never allocated twice.

## 4. Indian Transaction Cost Model (`NSECostModel`)
Date-aware schedule verified against official Upstox / NSE / statutory rates (`effective_from = 2024-10-01`):
* **Brokerage:** Lower of `₹20` or `0.1%` per executed order (Buy & Sell)
* **STT:** `0.025%` on Sell side only
* **NSE Exchange Transaction Charge:** `0.00322%` on both sides
* **SEBI Turnover Fee:** `0.0001%` (`₹10/crore`) on both sides
* **IPFT:** `0.0001%` on both sides
* **Stamp Duty:** `0.003%` on Buy side only
* **GST:** `18%` on `Brokerage + Exchange Txn + SEBI + IPFT`

## 5. Statistical & Out-of-Sample Protocol
* **Splits:** Strict chronological `train` (60%) / `validation` (20%) / untouched `holdout` (20%), plus walk-forward rolling evaluation.
* **Robustness Checks:** 500-sample bootstrap 95% CI on net expectancy per trade, Monte Carlo 95th-percentile max drawdown, and sensitivity sweeps across cost multiplier, reaction delay, and slippage.
* **Survivorship Bias Disclosure:** Using current Nifty 50 constituents without historical index membership introduces survivorship bias and is explicitly flagged in `DataIntegrityReport`.
