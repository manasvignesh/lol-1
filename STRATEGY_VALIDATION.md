# Strategy Validation Report (Real 12-Month Upstox NSE Data)

> **Date:** 2026-12-01  
> **Dataset:** `1,145,640` real Upstox `1m`/`5m`/`15m` candles across 10 sector-diverse Nifty 50 stocks (`RELIANCE`, `HDFCBANK`, `ICICIBANK`, `INFY`, `TCS`, `ITC`, `LT`, `BHARTIARTL`, `SUNPHARMA`, `MARUTI`) over 12 months (`data/nse_historical_12m.db`).  
> **Split:** Chronological `train` (`687,390` bars, 60%) / `val` (`229,130` bars, 20%) / untouched `holdout` (`229,120` bars, 20%).  
> **Simulation Assumptions:** `₹1,00,000` capital, `1%` risk/trade, `5s` manual reaction delay, `0.05%` slippage, `0.025%` half-spread, verified `NSECostModel` intraday charges, conservative ambiguous-bar SL, mandatory `15:20 IST` EOD close.  
> **Full Results:** `reports/phase6_1_historical_validation.json`

---

## 1. Explicit Strategy Classification List (Untouched Holdout)

| Strategy ID | Type | Qualification Status | Holdout Trades | Gross P&L | Charges & Friction | Net P&L | Profit Factor | Max DD | Eligible for Real-Money Alerts? |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `trend_pullback` | Hypothesis 1 | **`FAILED`** | `304` | `-₹34,374.82` | `₹29,644.16` | **`-₹64,018.98`** | `0.072` | `64.02%` | **NO** |
| `volume_breakout` | Hypothesis 2 | **`FAILED`** | `224` | `-₹7,647.14` | `₹28,788.25` | **`-₹36,435.39`** | `0.299` | `36.44%` | **NO** |
| `opening_range_breakout` | Hypothesis 3 | **`FAILED`** | `618` | `-₹32,751.94` | `₹57,632.29` | **`-₹90,384.23`** | `0.004` | `90.38%` | **NO** |
| `vwap_mean_reversion` | Hypothesis 4 | **`FAILED`** | `81` | `-₹16,899.22` | `₹14,563.22` | **`-₹31,462.44`** | `0.037` | `31.46%` | **NO** |
| `baseline_no_trade` | Baseline | **`INCONCLUSIVE`** | `0` | `₹0.00` | `₹0.00` | **`₹0.00`** | `0.000` | `0.00%` | **NO** |
| `baseline_ema_crossover` | Baseline | **`FAILED`** | `461` | `-₹24,637.88` | `₹39,848.75` | **`-₹64,486.63`** | `0.169` | `64.59%` | **NO** |
| `baseline_opening_momentum` | Baseline | **`FAILED`** | `513` | `-₹20,871.50` | `₹43,947.65` | **`-₹64,819.15`** | `0.129` | `64.87%` | **NO** |

### Key Conclusions
* **PASSED:** None (`0`)
* **FAILED:** All 4 hypothesis strategies + 2 active baselines (`6`)
* **INCONCLUSIVE:** `baseline_no_trade` (`1`) — **outperformed every active strategy** by preserving 100% of capital.
* **Diagnosis:** High-frequency 1m/5m intraday cash-equity long-only entries suffered both negative gross expectancy and heavy Indian transaction-cost/slippage drag (`₹14.5k–₹57.6k` over the holdout window).
* **Policy Enforced:** Frozen thresholds were **not** altered; **zero** strategies are eligible for real-money alerts.
