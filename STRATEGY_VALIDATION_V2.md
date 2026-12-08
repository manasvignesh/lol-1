# Strategy Validation Report V2 (Phase 6.2 Audited Full-Market Revalidation)

> **Date:** 2026-12-01  
> **Dataset:** `data/nse_historical_50_12m.db` (`5,862,182` real Upstox `1m`/`5m`/`15m` candles across all **50 Nifty 50 constituents** + independently verified **`NSE_INDEX|Nifty 50`** over 243 trading sessions from `2025-12-05` to `2026-11-30`)  
> **Survivorship Bias Label:** **`CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT`**  
> **Engine Guarantees:** Zero 5m/15m look-ahead bias (`completed_at_ist` replay), unified cost-aware `PositionSizer` (`0` non-gap SL planned-risk violations), fixed non-double-counted slippage/spread, trading-day-aligned IST splits, frozen strategy parameters untouched.  
> **Machine Reports:** [strategy_comparison.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/strategy_comparison.json) | [benchmark_metrics.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/benchmark_metrics.json) | [split_boundaries.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/split_boundaries.json) | [risk_reconciliation.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/risk_reconciliation.json)

---

## 1. Trading-Day-Aligned Split Boundaries (`Asia/Kolkata`)

| Split | Date Window | Trading Days | Total Bars | `1m` Bars | `5m` Bars | `15m` Bars | Nifty 50 Index Return (Max DD) | 50-Stock Eq-Wt Buy & Hold |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`train` (~60%)** | `2025-12-05` $\rightarrow$ `2026-07-09` | `145` | `3,507,818` | `2,769,330` | `553,866` | `184,622` | `-7.76%` (`15.89%`) | `-2.28%` (`₹97,720.00`) |
| **`validation` (~20%)** | `2026-07-10` $\rightarrow$ `2026-09-17` | `49` | `1,187,025` | `937,125` | `187,425` | `62,475` | `-3.54%` (`6.69%`) | `-2.50%` (`₹97,500.00`) |
| **`holdout` (~20%, Untouched)** | `2026-09-18` $\rightarrow$ `2026-11-30` | `49` | `1,167,339` | `921,570` | `184,314` | `61,455` | **`+11.30%`** (`5.57%`) | **`+6.79%`** (`₹106,790.00`) |

Zero trading days cross any split boundary across any symbol or timeframe.

---

## 2. Explicit Holdout Strategy & Baseline Qualification Matrix (`2026-09-18` $\rightarrow$ `2026-11-30`)

*Starting capital: `₹1,00,000.00` | Per-trade risk budget: `1.0%` equity (`PositionSizer`) | Max simultaneous positions: `3` | Reaction delay: `5s` | Slippage: `0.05%`/side | Half-spread: `0.025%`/side*

| Strategy / Baseline | Trades (`Skipped`) | Win Rate | Gross P&L | Brokerage | Statutory | Spread | Slippage | Net P&L | PF | Max DD | Avg Hold (min) | Risk Violations | Qualification (`Real Alerts?`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `trend_pullback` | `565` (`5,034`) | `24.25%` | `-₹33,732.94` | `₹11,334.64` | `₹8,400.30` | `₹8,820.92` | `₹17,641.89` | **`-₹53,467.88`** | `0.282` | `53.54%` | `66.01` | `0` | **`FAILED`** (`NO`) |
| `volume_breakout` | `517` (`2,294`) | `25.34%` | `-₹34,543.94` | `₹12,726.86` | `₹8,357.40` | `₹8,414.39` | `₹16,828.90` | **`-₹55,628.20`** | `0.246` | `55.90%` | `60.72` | `0` | **`FAILED`** (`NO`) |
| `opening_range_breakout` | `1,436` (`4,078`) | `7.17%` | `-₹50,048.77` | `₹28,248.22` | `₹15,612.62` | `₹14,599.93` | `₹29,200.13` | **`-₹93,909.61`** | `0.047` | `93.91%` | `12.94` | `0` | **`FAILED`** (`NO`) |
| `vwap_mean_reversion` | `225` (`297`) | `25.78%` | `-₹17,523.03` | `₹6,741.95` | `₹6,154.23` | `₹6,850.96` | `₹13,702.02` | **`-₹30,419.21`** | `0.298` | `30.51%` | `47.07` | `0` | **`FAILED`** (`NO`) |
| `combined_4_strategies` | `873` (`13,296`) | `20.16%` | `-₹34,185.07` | `₹17,246.65` | `₹10,674.51` | `₹10,497.93` | `₹20,995.86` | **`-₹62,106.23`** | `0.228` | `62.12%` | `53.26` | `0` | **`FAILED`** (`NO`) |
| `baseline_no_trade` | `0` (`0`) | `0.00%` | `₹0.00` | `₹0.00` | `₹0.00` | `₹0.00` | `₹0.00` | **`₹0.00`** | `0.000` | `0.00%` | `0.00` | `0` | **`INCONCLUSIVE`** (`NO`) |
| `baseline_ema_crossover` | `641` (`15,673`) | `25.12%` | `-₹33,031.21` | `₹13,025.69` | `₹9,312.43` | `₹9,662.87` | `₹19,325.77` | **`-₹55,369.33`** | `0.312` | `55.47%` | `59.98` | `0` | **`FAILED`** (`NO`) |
| `baseline_opening_momentum` | `714` (`16,218`) | `25.91%` | `-₹28,568.16` | `₹13,147.47` | `₹9,043.67` | `₹9,259.35` | `₹18,518.71` | **`-₹50,759.30`** | `0.283` | `50.76%` | `52.44` | `0` | **`FAILED`** (`NO`) |

> **Note:** `Statutory` = `total_statutory_and_brokerage - brokerage` (`STT + NSE txn + SEBI + IPFT + stamp duty + GST`). Under `friction_included_in_prices=True`, `Spread` and `Slippage` are already baked directly into simulated entry/exit fills (hence reflected inside `Gross P&L`) and also reported itemized in `Total Friction` without double deduction.

---

## 3. Holdout Statistical Distribution & Risk Metrics

| Strategy | Avg Win | Avg Loss | Expectancy / Trade | 95% Bootstrap CI | MC 95th-Pct DD | Max Consec. Losses | Sharpe | Sortino | Avg Cap Util |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `trend_pullback` | `₹153.63` | `-₹174.10` | `-₹94.63` | `[-₹118.17, -₹73.97]` | `64.54%` | `23` | `-18.880` | `-11.708` | `31.25%` |
| `volume_breakout` | `₹138.45` | `-₹191.10` | `-₹107.60` | `[-₹128.34, -₹87.30]` | `64.52%` | `26` | `-16.555` | `-10.621` | `32.58%` |
| `opening_range_breakout` | `₹44.48` | `-₹73.89` | `-₹65.40` | `[-₹70.93, -₹60.47]` | `100.62%` | `100` | `-24.236` | `-13.321` | `20.35%` |
| `vwap_mean_reversion` | `₹222.93` | `-₹259.58` | `-₹135.20` | `[-₹173.06, -₹100.82]` | `37.73%` | `13` | `-14.237` | `-9.762` | `60.94%` |
| `combined_4_strategies` | `₹104.45` | `-₹115.48` | `-₹71.14` | `[-₹81.98, -₹59.42]` | `70.19%` | `30` | `-16.879` | `-10.814` | `24.07%` |
| `baseline_ema_crossover` | `₹155.80` | `-₹167.61` | `-₹86.38` | `[-₹106.46, -₹68.88]` | `66.24%` | `24` | `-15.992` | `-10.779` | `30.18%` |
| `baseline_opening_momentum` | `₹108.33` | `-₹133.84` | `-₹71.09` | `[-₹86.39, -₹54.77]` | `60.16%` | `16` | `-17.766` | `-10.960` | `25.96%` |

---

## 4. Cross-Split Consistency (`train` $\rightarrow$ `validation` $\rightarrow$ `holdout`)

| Strategy | Train Net P&L (PF, Trades) | Validation Net P&L (PF, Trades) | Holdout Net P&L (PF, Trades) | Walk-Forward Positive Ratio | Verdict Across All 3 Splits |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `trend_pullback` | `-₹91,211.63` (`0.245`, `1,469`) | `-₹50,475.26` (`0.234`, `562`) | `-₹53,467.88` (`0.282`, `565`) | `0.00` | **`FAILED`** across all 3 splits |
| `volume_breakout` | `-₹93,106.34` (`0.208`, `1,447`) | `-₹46,343.92` (`0.303`, `543`) | `-₹55,628.20` (`0.246`, `517`) | `0.00` | **`FAILED`** across all 3 splits |
| `opening_range_breakout` | `-₹99,753.04` (`0.028`, `2,633`) | `-₹94,281.14` (`0.044`, `1,354`) | `-₹93,909.61` (`0.047`, `1,436`) | `0.00` | **`FAILED`** across all 3 splits |
| `vwap_mean_reversion` | `-₹77,803.34` (`0.239`, `722`) | `-₹46,248.13` (`0.145`, `274`) | `-₹30,419.21` (`0.298`, `225`) | `0.00` | **`FAILED`** across all 3 splits |
| `combined_4_strategies` | `-₹97,812.18` (`0.167`, `2,400`) | `-₹72,810.98` (`0.146`, `880`) | `-₹62,106.23` (`0.228`, `873`) | `0.00` | **`FAILED`** across all 3 splits |
| `baseline_no_trade` | `₹0.00` (`0.000`, `0`) | `₹0.00` (`0.000`, `0`) | `₹0.00` (`0.000`, `0`) | `0.00` | **`INCONCLUSIVE`** (Best capital preservation) |
| `baseline_ema_crossover` | `-₹92,319.26` (`0.265`, `1,849`) | `-₹54,044.60` (`0.284`, `662`) | `-₹55,369.33` (`0.312`, `641`) | `0.00` | **`FAILED`** across all 3 splits |
| `baseline_opening_momentum` | `-₹96,055.04` (`0.201`, `2,217`) | `-₹61,450.51` (`0.181`, `769`) | `-₹50,759.30` (`0.283`, `714`) | `0.00` | **`FAILED`** across all 3 splits |

---

## 5. Holdout Monthly, Sector & Stock Attribution

* **Monthly Returns (Holdout `2026-09` / `2026-10` / `2026-11`):** Every active strategy was net negative in every single holdout month (`trend_pullback`: `-₹12,272.54` / `-₹25,404.44` / `-₹15,790.90`; `vwap_mean_reversion`: `-₹5,456.07` / `-₹13,278.94` / `-₹11,684.20`; `combined_4_strategies`: `-₹19,096.55` / `-₹29,778.68` / `-₹13,231.00`).
* **Sector Attribution (Holdout):** Broad-based losses across all 16 Nifty 50 sectors (no single sector consistently profitable). Heaviest combined losses occurred in `BANKING` (`-₹9,786.61`), `IT` (`-₹7,075.11`), `FINANCE` (`-₹5,149.40`), `AUTO` (`-₹5,070.55`), `METALS` (`-₹4,278.40`), `PHARMA` (`-₹4,234.40`), and `ENERGY` (`-₹4,200.88`).
* **Best & Worst Holdout Stocks (Sample):**
  * `trend_pullback`: Best `BRITANNIA` (`-₹45.81`), Worst `BAJAJ-AUTO` (`-₹3,526.23`).
  * `vwap_mean_reversion`: Best `HDFCBANK` (`+₹756.67`), `MARUTI` (`+₹580.92`), `HCLTECH` (`+₹462.88`); Worst `POWERGRID` (`-₹2,475.74`).
  * `combined_4_strategies`: Best `BAJAJ-AUTO` (`+₹455.76`); Worst `BEL` (`-₹3,729.37`).

---

## 6. Scientific Conclusions & Eligibility Decision

1. **Infrastructure Integrity Verified:** Removing `5m`/`15m` look-ahead bias, eliminating double-deducted friction, unifying sizing with live `PositionSizer`, wiring real `NSE_INDEX|Nifty 50` candles, and testing all 50 Nifty 50 constituents slightly improved raw profit factors relative to the Phase 6.1 bug-affected 10-stock run (`trend_pullback` PF `0.072 -> 0.282`, `vwap_mean_reversion` PF `0.037 -> 0.298`) primarily because double-slippage was fixed and position sizes honored cost-aware risk limits (`0` risk violations vs `₹1,239` violations before).
2. **Core Alpha Finding Unchanged:** Even during a strong `+11.30%` Nifty 50 holdout rally (`+6.79%` equal-weight 50-stock return) and *despite* upward `CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT`, **all four frozen strategies and both active baselines fail profitability gates across `train`, `validation`, and `holdout` (`PF 0.028–0.312`, 100% negative months)**. High-frequency 1m/5m cash-equity long-only trading incurs `~₹20k–₹44k` of transaction costs & slippage per 49-day split on `₹1,00,000` capital while lacking positive gross edge.
3. **Capital Preservation Winner:** `baseline_no_trade` (`INCONCLUSIVE`, `₹0.00` net P&L, `0%` drawdown) outperformed every active strategy.
4. **Eligibility Decision:** **ZERO (`0`) strategies are qualified for Phase 7 real-money alerts.** Real-money execution/alerts remain strictly **DISABLED** (`mode="research_paper"`).

---

## 7. Trade Logs Exported (`reports/phase6_2/`)

Both CSV and JSON trade logs are saved for every holdout run:
* [trades_trend_pullback.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/trades_trend_pullback.csv) / `.json`
* [trades_volume_breakout.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/trades_volume_breakout.csv) / `.json`
* [trades_opening_range_breakout.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/trades_opening_range_breakout.csv) / `.json`
* [trades_vwap_mean_reversion.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/trades_vwap_mean_reversion.csv) / `.json`
* [trades_combined_4_strategies.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/trades_combined_4_strategies.csv) / `.json`
* [trades_baseline_no_trade.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/trades_baseline_no_trade.csv) / `.json`
* [trades_baseline_ema_crossover.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/trades_baseline_ema_crossover.csv) / `.json`
* [trades_baseline_opening_momentum.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/trades_baseline_opening_momentum.csv) / `.json`
