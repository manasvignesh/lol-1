# Phase 6.3 Strategy Research Report

> **Date:** 2026-12-01  
> **Verdict:** **`NO EDGE FOUND`**  
> **Scope:** Independent statistical research across the 12-month audited Nifty 50 + `NSE_INDEX|Nifty 50` dataset ([nse_historical_50_12m.db](file:///c:/Users/Manas/OneDrive/Documents/trading/data/nse_historical_50_12m.db), `5,862,182` real Upstox candles).  
> **Data-Discipline Policy:**  
> * Discovery performed strictly on **`TRAIN`** (`2025-12-05` $\rightarrow$ `2026-07-09`, `145` trading days).  
> * Out-of-sample selection evaluated strictly on **`VALIDATION`** (`2026-07-10` $\rightarrow$ `2026-09-17`, `49` trading days).  
> * **`HOLDOUT`** (`2026-09-18` $\rightarrow$ `2026-11-30`, `49` trading days) remained **untouched** for all Phase 6.3 discovery and selection; no candidate cleared `TRAIN` + `VALIDATION` gates to warrant a final holdout evaluation.  
> * Four existing frozen strategies ([strategies/](file:///c:/Users/Manas/OneDrive/Documents/trading/src/nse_assistant/strategies)) and all Phase 6.1 / 6.2 artifacts remain completely unmodified.  
> * Survivorship label preserved explicitly: `CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT`.

---

## 1. Pre-Registered Statistical Acceptance Criteria & Sample Requirements

To prevent data-mining illusions, small-sample luck, or cost blindness, every Phase 6.3 candidate had to clear **all** pre-registered statistical gates independently on `TRAIN` (`145d`), `VALIDATION` (`49d`), and untouched `HOLDOUT` (`49d`):

| Gate Criterion | Required Threshold | Rationale |
| :--- | :--- | :--- |
| **Minimum Sample Size** | `>= 60` trades (`TRAIN`), `>= 30` (`VALIDATION` & `HOLDOUT`) | Reject thin statistical flukes (`< 30` trades flagged `INCONCLUSIVE`). |
| **Positive Expectancy** | `net_pnl_inr > 0` & `expected_net_pnl_per_trade_inr > 0` | Must remain positive after full brokerage, STT, exchange/SEBI/IPFT/stamp/GST, `0.05%` slippage, `0.025%` half-spread, and `5s` adverse open delay. |
| **Bootstrap Confidence** | `bootstrap_ci_95_inr[0] > 0` (`500` resamples) | Lower 95% confidence bound on per-trade net expectancy must strictly exceed zero. |
| **Profit Factor & Drawdown** | `profit_factor >= 1.25` and `max_drawdown_pct <= 15.0%` | Consistent with frozen `QualificationThresholds`. |
| **Concentration Stability** | `leave_best_stock_out_net_inr > 0` AND `leave_top5pct_trades_out_net_inr > 0` | Edge cannot depend on 1 stock or top 5% outlier windfalls. |
| **Temporal Consistency** | `walk_forward_positive_ratio >= 0.60` (monthly net P&L) | Must work across multiple calendar months, not one lucky week. |
| **Risk Compliance** | `risk_budget_violations == 0` | Exact adherence to `1.0%` equity planned-risk limit on non-gap SL exits. |

---

## 2. Structural Root Causes Uncovered in `TRAIN` Forensics

Full trade-level diagnostics across `10,337` individual `TRAIN` trades ([TRADE_FORENSICS_V2.md](file:///c:/Users/Manas/OneDrive/Documents/trading/TRADE_FORENSICS_V2.md)) isolated five structural causes behind negative frozen performance:

1. **Friction Hurdle Exceeds Micro-Scalp Targets (`ORB`):** `opening_range_breakout` had an average target distance of **`0.223%`**, below the **`~0.31%`** round-trip cost + slippage + spread hurdle on `~₹30,000–₹40,000` cash positions. Even among `906` `ORB` trades that hit `TARGET`, only `16.78%` were net positive (`-₹5.90` average net P&L per `TARGET` hit!).
2. **Broken Regime Gate in `OpportunityRanker`:** `RankingWeights.min_score_threshold = 35.0` vs. `regime_match_weight = 25.0` permitted long entries with `regime_score = 0.0` (`3,388` long entries inside `TRENDING_BEARISH`, losing `-₹61.74/trade`; `541` long entries inside `BEARISH_ALIGNED`, losing `-₹97.14/trade`).
3. **Opening & Late-Afternoon Degradation:** `09:15–09:44` lost `-₹76.85/trade` and `14:45–15:20` collapsed to `8.08%` win rate (`PF = 0.052`) due to forced `15:20 IST` EOD square-off before covering friction.
4. **Negative Raw Price Expectancy Even Without Costs (`E12Z_*`):** Removing **100%** of brokerage, STT, taxes, slippage, spread, and reaction delay on `TRAIN` proved that **all four frozen strategies STILL fail with negative gross price expectancy**:
   * `E12Z_trend_pullback_zero_cost`: `-₹28,578.40`, `PF = 0.799`, `95% CI = [-₹34.85, -₹3.08]`
   * `E12Z_volume_breakout_zero_cost`: `-₹26,185.25`, `PF = 0.813`, `95% CI = [-₹34.54, -₹1.53]`
   * `E12Z_orb_zero_cost`: `-₹17,359.56`, `PF = 0.925`, `95% CI = [-₹9.04, +₹1.26]`
   * `E12Z_vwap_mr_zero_cost`: `-₹342.26`, `PF = 0.996`, `95% CI = [-₹24.46, +₹25.18]`
5. **Failure of Heuristic Score Separation:** Higher `ranking_score >= 70` trades lost `-₹61.79` (`trend_pullback`) and `-₹68.12` (`volume_breakout`), showing no monotonic alpha gradient.

---

## 3. Research Findings Across `16` Tested Hypotheses (`56` Total Registry Runs)

Full records are logged in [EXPERIMENT_REGISTRY.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/EXPERIMENT_REGISTRY.csv) and [STRATEGY_CANDIDATES.md](file:///c:/Users/Manas/OneDrive/Documents/trading/STRATEGY_CANDIDATES.md). Key scientific findings:

### 3.1 Does Lower Turnover + Hard Regime Filtering + Wider Targets Improve Returns?
**Yes substantially in relative terms — but NEVER enough to become profitable:**
* Cutting `trend_pullback` from `1,469` trades (`TRAIN`) down to `211` strictly `15m`/Nifty-aligned trades with `>= 1.0%` targets (`E01`) cut net loss from **`-₹91,211.63` (`PF = 0.245`)** to **`-₹29,495.45` (`PF = 0.405`)**.
* Similarly across `TRAIN`: `E04_vwap_mr_reversal_confirmed` cut losses to `-₹8,286.99` (`PF = 0.591`, `n=61`), `E05_rs_leader_momentum_15m` reached `PF = 0.512` (`-₹22,406.79`), and `E07_vwap_pullback_leader` reached `PF = 0.527` (`-₹18,095.79`).
* On **zero-cost** diagnostics (`E12Z_*`), only two strict hypotheses turned even marginally positive before costs: `E12Z_E04_vwap_rev_zero_cost` (`+₹3,616.43`, `PF = 1.248`, `n=60`, `CI = [-₹137.36, +₹222.73]`, `leave_best_stock = -₹45.76`) and `E12Z_E05_rs_leader_zero_cost` (`+₹1,681.71`, `PF = 1.044`, `CI = [-₹85.47, +₹99.52]`, `leave_best_stock = -₹3,325.42`). Neither survived leave-best-stock-out or zero-bound CI tests even at zero friction, and `E04` collapsed out-of-sample on `VALIDATION` (`-₹5,378.90` gross / `-₹6,603.64` net, `PF = 0.243`).

### 3.2 Do Orthogonal Strategies or Symmetric Intraday MIS Shorting Unlock Edge?
* **Symmetric Two-Sided MIS (`long_only=False`):** Because `TRAIN` (`2025-12-05..2026-07-09`) saw Nifty fall `-7.76%`, we explicitly tested symmetric Long+Short MIS momentum (`E13`, `n=432`: `233L/199S`) and symmetric VWAP exhaustion fade (`E14`, `n=93`: `43L/50S`). Both lost substantially after NSE intraday costs (`E13`: `-₹36,357.26`, `PF = 0.564`; `E14`: `-₹10,352.40`, `PF = 0.643`).
* **Oversold Morning Rebound (`E15`):** Buying `>= 1.2%` intraday dips at `RSI_15m <= 35` lost `-₹19,262.40` (`PF = 0.627`, `n=261`) on `TRAIN`.
* **Multi-Hour 15m 20-Bar Breakout (`E16`, wide `1.8% SL / 3.0% TGT`):** Achieved our highest real-cost `TRAIN` profit factor (`0.685`), yet still finished deeply negative (`-₹12,895.52`, `gross = -₹3,139.01`, `CI = [-₹152.24, +₹1.99]`).
* **Out-of-Sample `VALIDATION` Confirmation:** Across all `E01`–`E11` tested out-of-sample on `VALIDATION` (`49d`), **zero** candidates achieved positive net P&L or PF (`net` ranged from `-₹3,963.41` to `-₹14,640.93`, `PF 0.083–0.602`, `0/10` passed).

---

## 4. Scientific Conclusion: **`NO EDGE FOUND`**

Under realistic NSE cash-equity intraday execution (`5s` reaction delay, `0.05%` slippage + `0.025%` half-spread per side, full Upstox/NSE statutory charges, zero look-ahead, and `1%` cost-aware sizing), **no tested single-timeframe, multi-timeframe, breakout, VWAP pullback, mean-reversion, relative-strength, or symmetric MIS intraday OHLCV rule produces a statistically defensible positive net expectancy edge on Nifty 50 stocks** — even *with* `CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT`.

Why:
1. Typical 5m–15m large-cap Nifty 50 intraday signal predictability is at or below noise (`raw zero-cost PF 0.80–1.04`, at best `+₹9–₹60/trade` gross drift on thin samples).
2. Realistic round-trip execution friction (`~0.31%` per trade = `~₹100–₹190/trade` on `₹30k–₹100k` positions) structurally exceeds any residual intraday signal drift.
3. `baseline_no_trade` (`₹0.00` net, `0%` DD) outperforms **every single active frozen and experimental intraday rule** across both `TRAIN` and `VALIDATION`.

**Recommendation:** Keep real-money trading/alerts strictly **DISABLED**. Do **NOT** proceed to Phase 7.
