# Trade-Level Forensics V2 (`TRAIN` Discovery Split Analysis)

> **Date:** 2026-12-01  
> **Discovery Split Analyzed:** `TRAIN` only (`2025-12-05` $\rightarrow$ `2026-07-09`, `145` NSE trading sessions, `10,337` individual trades across 4 frozen strategies + 2 active baselines).  
> **Data-Discipline Guarantee:** **`HOLDOUT` (`2026-09-18` $\rightarrow$ `2026-11-30`) was NOT inspected or used to derive any filters or hypotheses.**  
> **Artifacts:** [train_forensics_summary.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_3/forensics/train_forensics_summary.json) & `reports/phase6_3/forensics/train_trades_*.csv`  
> **Dataset Label:** `CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT`

---

## 1. Combined Active Trade Corpus Breakdown (`TRAIN`, $N = 10,337$)

### 1.1 By Strategy

| Strategy / Baseline | Trades | Net Win Rate | Avg Gross / Trade | Avg Net / Trade | Profit Factor | Avg Target Dist | Avg SL Dist | Avg Hold (min) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `opening_range_breakout` | `2,633` | `5.77%` | `-₹19.42` | `-₹37.89` | `0.028` | `0.223%` | `0.245%` | `14.21` |
| `baseline_opening_momentum` | `2,217` | `26.70%` | `-₹22.18` | `-₹43.33` | `0.201` | `0.503%` | `0.468%` | `56.08` |
| `baseline_ema_crossover` | `1,849` | `25.69%` | `-₹25.59` | `-₹49.93` | `0.265` | `0.708%` | `0.476%` | `66.86` |
| `trend_pullback` | `1,469` | `23.76%` | `-₹34.75` | `-₹62.09` | `0.245` | `0.689%` | `0.466%` | `74.64` |
| `volume_breakout` | `1,447` | `25.57%` | `-₹36.04` | `-₹64.34` | `0.208` | `0.877%` | `0.558%` | `69.83` |
| `vwap_mean_reversion` | `722` | `23.27%` | `-₹58.49` | `-₹107.76` | `0.239` | `0.600%` | `0.344%` | `46.12` |

### 1.2 By Exit Reason

| Exit Reason | Trades | Net Win Rate | Avg Gross / Trade | Avg Net / Trade | Avg Hold (min) | Diagnostic Finding |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `STOP_LOSS` | `6,000` (`58.0%`) | `0.00%` | `-₹78.81` | `-₹104.00` | `36.69` | Nearly 3 out of 5 entries stop out quickly. |
| `TARGET` | `2,907` (`28.1%`) | `66.46%` | `+₹63.97` | `+₹40.14` | `50.57` | **`33.5%` of `TARGET` hits still end net negative** (`ORB`: `906` targets, avg `-₹5.90` net!). |
| `EOD_CLOSE` | `1,407` (`13.6%`) | `12.37%` | `-₹3.68` | `-₹29.56` | `114.95` | Mandatory `15:20 IST` closure suffers net charge drag. |
| `STOP_LOSS_GAP` | `21` (`0.2%`) | `0.00%` | `-₹44.80` | `-₹64.88` | `20.10` | Un-capped gap slippage remains visible (`0.2%` of exits). |
| `STOP_LOSS_AMBIGUOUS` | `2` (`0.02%`) | `0.00%` | `-₹2.41` | `-₹4.38` | `39.00` | Conservative tie-break rule triggered twice. |

---

## 2. Regime, Alignment, Time-of-Day & Friction Diagnostics (`TRAIN`)

### 2.1 By Time-of-Day (`IST`)

| Entry Window | Trades | Net Win Rate | Avg Gross / Trade | Avg Net / Trade | Profit Factor | Avg Hold (min) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `09:15-09:44` | `1,705` | `31.32%` | `-₹46.19` | `-₹76.85` | `0.261` | `75.66` |
| `09:45-10:29` | `1,355` | `26.42%` | `-₹19.46` | `-₹42.70` | `0.323` | `69.31` |
| `10:30-11:59` | `2,398` | `20.06%` | `-₹24.37` | `-₹48.00` | `0.219` | `54.40` |
| `12:00-13:29` | `2,532` | `15.84%` | `-₹25.61` | `-₹48.51` | `0.145` | `43.24` |
| `13:30-14:44` | `1,419` | `18.11%` | `-₹27.69` | `-₹52.09` | `0.109` | `36.89` |
| `14:45-15:20` | `928` | `8.08%` | `-₹27.29` | `-₹53.36` | `0.052` | `15.24` |

* **Finding:** Late afternoon (`14:45-15:20`) collapses to `8.08%` net win rate (`PF=0.052`) because positions are force-squared at `15:20 IST` after ~15 minutes without time to cover `~0.31%` friction. Opening volatility (`09:15-09:44`) incurs the largest per-trade loss (`-₹76.85`).

### 2.2 By Nifty 50 Index Direction, Market Regime & MTF Alignment

| Dimension | Bucket | Trades | Avg Gross / Trade | Avg Net / Trade | Profit Factor |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Market Regime** | `TRENDING_BULLISH` | `2,930` | `-₹21.75` | `-₹43.59` | `0.226` |
| | `RANGING` | `3,991` | `-₹27.55` | `-₹52.92` | `0.197` |
| | `TRENDING_BEARISH` | `3,388` | `-₹34.86` | `-₹61.74` | `0.191` |
| | `UNKNOWN` | `28` | `-₹44.18` | `-₹77.23` | `0.052` |
| **Nifty Direction** | `BULLISH` | `4,058` | `-₹22.69` | `-₹45.17` | `0.210` |
| | `NEUTRAL` | `2,166` | `-₹24.43` | `-₹49.63` | `0.236` |
| | `BEARISH` | `4,085` | `-₹35.94` | `-₹62.98` | `0.180` |
| **MTF Alignment** | `BULLISH_ALIGNED` | `4,065` | `-₹28.47` | `-₹53.64` | `0.198` |
| | `MIXED_BULLISH` | `3,621` | `-₹25.33` | `-₹47.53` | `0.196` |
| | `NEUTRAL` | `1,448` | `-₹24.24` | `-₹45.98` | `0.202` |
| | `MIXED_BEARISH` | `662` | `-₹31.63` | `-₹61.89` | `0.228` |
| | `BEARISH_ALIGNED` | `541` | `-₹54.61` | `-₹97.14` | `0.211` |

* **Finding 1 — Broken Regime Gate:** `OpportunityRanker` sets `min_score_threshold = 35.0` while awarding `25.0` points for `regime_score`. Thus, long-only signals easily score `40–65` even when `regime_score = 0.0`, causing **`3,388` long entries inside `TRENDING_BEARISH`** and **`541` long entries inside `BEARISH_ALIGNED` stocks (`-₹97.14/trade`)**.
* **Finding 2 — Negative Gross Expectancy:** Crucially, **even `Avg Gross / Trade` (before brokerage & statutory taxes, and *before* zeroing slippage/spread) is negative across every regime, every MTF bucket, every time window, and all 4 strategies (`-₹19.42` to `-₹58.49`)**. This proves the frozen 1m/5m signal definitions fail on raw price signal quality, not solely via statutory taxes.
* **Finding 3 — Target Distance vs. Cost Hurdle:** Every target bucket `< 0.4%`, `0.4–0.8%`, `0.8–1.2%`, and `>= 1.2%` remained net negative across the 4 frozen strategies (`trend_pullback >= 1.2%`: `78` trades, `expG=-₹19.89`, `expN=-₹54.25`; `vwap_mean_reversion >= 1.2%`: `22` trades, `expG=+₹1.83`, `expN=-₹46.42`).
* **Finding 4 — Ranking Score Monotonicity Fails:** High `ranking_score >= 70` trades lost `-₹61.79` (`trend_pullback`) and `-₹68.12` (`volume_breakout`), performing worse or similarly to `< 50` trades (`-₹48.52` and `-₹39.19`), confirming the heuristic score weights lack predictive separation.
* **Finding 5 — Cross-Stock Incidence:** Out of `200` `(strategy × Nifty-50 stock)` pairs on `TRAIN`, only `5` (`2.5%`) finished net positive (`TCS`, `KOTAKBANK`, `TATACONSUM`, `SHRIRAMFIN`, `HINDALCO` — each `13–32` trades), consistent with random noise around a negative population mean.

---

## 3. Research Hypotheses Derived From Forensics

To test whether a defensible intraday edge exists after eliminating the observed failure modes:
1. **Hard regime & Nifty alignment gating** (reject all `TRENDING_BEARISH`, `BEARISH_ALIGNED`, `14:15–15:20`, and `09:15–09:45` noise).
2. **Shift primary decision horizon to `15m` bars + wider stops & targets** (`target >= 0.9%–1.5%`) so round-trip transaction costs (`~0.31%`) cannot overwhelm targets (`<= 25%` of reward instead of `>= 100%`).
3. **Slash turnover cleanly (`<= 1 trade/stock/day`, `cooldown >= 30m`)** and test institutional Relative Strength leadership (`E05`, `E08`, `E11`), volatility-contraction Bollinger squeeze breakouts (`E06`), VWAP pullback & reversal (`E04`, `E07`), and RSI oversold dips inside `15m` uptrends (`E10`).
