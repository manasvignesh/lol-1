# Phase 6.3 Candidate Evaluation Matrix

> **Date:** 2026-12-01  
> **Registry Source:** [EXPERIMENT_REGISTRY.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/EXPERIMENT_REGISTRY.csv) (`56` logged experiments)  
> **Overall Qualification Verdict:** **`0` Qualified Candidates (`NO EDGE FOUND`)**

---

## 1. Phase 6.3 Experimental Candidates (`TRAIN` Discovery vs. `VALIDATION` Selection)

*All real-cost runs use `₹1,00,000` capital, `1%` cost-aware risk/trade, `5s` reaction delay, `0.05%` slippage + `0.025%` half-spread per side, full Upstox/NSE schedule, and zero `5m`/`15m` look-ahead bias.*

| Candidate ID | Hypothesis Summary | `TRAIN` (`145d`) Trades / Net P&L (`PF`) | `TRAIN` Leave-Best-Stock / 95% CI | `VALIDATION` (`49d`) Trades / Net P&L (`PF`) | `HOLDOUT` Touched? | Final Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `E01_trend_pullback_strict_15m` | 15m/Nifty aligned pullback, `>=1.0%` tgt, 1/day | `211` / `-₹29,495.45` (`0.405`) | `-₹30,494` / `[-198.2, -73.1]` | `68` / `-₹8,680.07` (`0.317`) | No | **REJECTED (`FAILED`)** |
| `E02_volume_breakout_strict_15m` | 15m breakout, `>=2x` vol, RS `>=0.25`, `>=1.0%` tgt | `159` / `-₹24,181.17` (`0.478`) | `-₹25,276` / `[-239.0, -68.4]` | `45` / `-₹10,856.00` (`0.362`) | No | **REJECTED (`FAILED`)** |
| `E03_wide_orb30_regime` | 30m ORB (`>=0.45%`), 5m close, Nifty bull, `>=1.2%` tgt | `186` / `-₹23,959.54` (`0.548`) | `-₹27,065` / `[-214.1, -46.2]` | `47` / `-₹14,640.93` (`0.083`) | No | **REJECTED (`FAILED`)** |
| `E04_vwap_mr_reversal_confirmed` | Deep VWAP oversold + green 1m turn, `>=0.9%` tgt | `61` / `-₹8,286.99` (`0.591`) | `-₹10,823` / `[-290.9, +23.2]` | `16` / `-₹6,603.64` (`0.243`) | No | **REJECTED (`FAILED`/`INC`)** |
| `E05_rs_leader_momentum_15m` | RS `>=0.40`, sector `>0.15`, ADX `>=22`, `2/3 ATR_15m` | `198` / `-₹22,406.79` (`0.512`) | `-₹24,864` / `[-171.1, -45.8]` | `45` / `-₹6,128.24` (`0.438`) | No | **REJECTED (`FAILED`)** |
| `E06_bb_squeeze_breakout_15m` | 15m BB width `<=1.2%` squeeze breakout, `>=1.8x` vol | `58` / `-₹18,565.30` (`0.189`) | `-₹19,703` / `[-428.9, -189.4]` | `22` / `-₹3,963.41` (`0.502`) | No | **REJECTED (`FAILED`/`INC`)** |
| `E07_vwap_pullback_leader` | Bullish leader pullback to VWAP (`<=0.4 ATR_5m`) | `146` / `-₹18,095.79` (`0.527`) | `-₹20,551` / `[-219.0, -34.1]` | `31` / `-₹9,032.35` (`0.273`) | No | **REJECTED (`FAILED`)** |
| `E08_low_turnover_single_hold` | Single daily 10:30–11:30 RS leader (`2% SL / 3% TGT`) | `210` / `-₹23,602.73` (`0.427`) | `-₹24,438` / `[-158.7, -64.1]` | `48` / `-₹6,853.67` (`0.245`) | No | **REJECTED (`FAILED`)** |
| `E10_rsi_dip_in_bull_trend_15m` | 5m RSI `<=35` + green 1m inside 15m uptrend | `225` / `-₹37,061.54` (`0.369`) | `-₹38,773` / `[-225.2, -98.4]` | `76` / `-₹6,613.80` (`0.602`) | No | **REJECTED (`FAILED`)** |
| `E11_afternoon_leader_continuation` | Strict 13:00–14:00 aligned RS breakout (`>=1.3x` vol) | `0` / `₹0.00` (`0.000`) | `₹0` / `None` | `0` / `₹0.00` (`0.000`) | No | **REJECTED (`INCONCLUSIVE`)** |
| `E13_two_sided_mis_momentum` | **MIS L+S:** Long RS leaders / Short RS laggards | `432` (`233L/199S`) / `-₹36,357.26` (`0.564`) | `-₹38,443` / `[-122.3, -45.2]` | *Not promoted* | No | **REJECTED (`FAILED`)** |
| `E14_two_sided_mis_vwap_fade` | **MIS L+S:** Ranging VWAP extreme reversal fade | `93` (`43L/50S`) / `-₹10,352.40` (`0.643`) | `-₹11,810` / `[-234.3, +17.1]` | *Not promoted* | No | **REJECTED (`FAILED`)** |
| `E15_oversold_morning_rebound` | Morning drop `>=1.2%` + `RSI_15m<=35` + rebound | `261` / `-₹19,262.40` (`0.627`) | `-₹21,228` / `[-123.5, -25.0]` | *Not promoted* | No | **REJECTED (`FAILED`)** |
| `E16_multi_hour_breakout_eod` | 15m 20-bar breakout (`1.8% SL / 3.0% TGT`) | `186` / `-₹12,895.52` (`0.685`) | `-₹17,086` / `[-152.2, +2.0]` | *Not promoted* | No | **REJECTED (`FAILED`)** |

---

## 2. Diagnostic Zero-Cost Raw-Signal Benchmarks (`E12Z_*`, `TRAIN` Only)

Testing pure price predictability with **zero** brokerage, **zero** STT/taxes, **zero** slippage/spread, and **zero** reaction delay:

| Diagnostic ID | Trades | Zero-Cost Net P&L | Zero-Cost PF | 95% Bootstrap CI | Leave-Best-Stock-Out | Diagnostic Conclusion |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `E12Z_trend_pullback_zero_cost` | `1,461` | `-₹28,578.40` | `0.799` | `[-₹34.85, -₹3.08]` | `-₹32,058.86` | Negative raw signal (`CI < 0`). |
| `E12Z_volume_breakout_zero_cost` | `1,398` | `-₹26,185.25` | `0.813` | `[-₹34.54, -₹1.53]` | `-₹28,965.69` | Negative raw signal (`CI < 0`). |
| `E12Z_orb_zero_cost` | `4,233` | `-₹17,359.56` | `0.925` | `[-₹9.04, +₹1.26]` | `-₹20,537.75` | Negative raw signal even frictionless. |
| `E12Z_vwap_mr_zero_cost` | `722` | `-₹342.26` | `0.996` | `[-₹24.46, +₹25.18]` | `-₹4,261.29` | Zero raw alpha (`PF ≈ 1.0`). |
| `E12Z_E01_strict_zero_cost` | `194` | `-₹5,120.47` | `0.871` | `[-₹109.33, +₹50.71]` | `-₹8,144.70` | Negative raw drift after strict filter. |
| `E12Z_E04_vwap_rev_zero_cost` | `60` | `+₹3,616.43` | `1.248` | `[-₹137.36, +₹222.73]` | `-₹45.76` | Tiny noisy drift (`1` stock flips negative; fails OOS & real costs). |
| `E12Z_E05_rs_leader_zero_cost` | `178` | `+₹1,681.71` | `1.044` | `[-₹85.47, +₹99.52]` | `-₹3,325.42` | Zero statistical confidence; overwhelmed ~10x by real costs. |
| `E12Z_E08_single_hold_zero_cost` | `203` | `-₹1,751.24` | `0.945` | `[-₹70.23, +₹58.78]` | `-₹4,284.86` | Negative raw drift. |

---

## 3. Baseline & Holdout Policy Verification

* All 4 Phase 6.2 frozen strategies (`trend_pullback`, `volume_breakout`, `opening_range_breakout`, `vwap_mean_reversion`) and active baselines (`baseline_ema_crossover`, `baseline_opening_momentum`) scored **`FAILED`** across `train`, `validation`, and `holdout` ([STRATEGY_VALIDATION_V2.md](file:///c:/Users/Manas/OneDrive/Documents/trading/STRATEGY_VALIDATION_V2.md)).
* `baseline_no_trade` (`INCONCLUSIVE`, `₹0.00`, `0%` DD) and passive benchmarks (`Nifty 50` holdout `+11.30%`, `50-stock Eq-Wt` holdout `+6.79%`) remain unchallenged.
* Because **zero (`0`)** Phase 6.3 candidates passed `TRAIN` or `VALIDATION` selection gates, **`HOLDOUT` was NOT touched for candidate evaluation**, preventing holdout contamination for any future research cycle.
* **Promoted to Phase 7:** **`NONE (0 strategies)`**. Verdict remains **`NO EDGE FOUND`**.
