# Phase 6.3 — Strategy Research & Edge Discovery Summary

> **Date:** 2026-12-01  
> **Final Verdict:** **`NO EDGE FOUND`**  
> **Phase 7 Authorization:** **DENIED / DO NOT PROCEED** (`mode="research_paper"` preserved; zero real-money alerts enabled).

---

## 1. Compliance & Constraint Checklist

| Constraint / Requirement | Status | Verification |
| :--- | :---: | :--- |
| Preserve all Phase 6.1 & Phase 6.2 datasets, reports & trade logs | **`PASS`** | [nse_historical_12m.db](file:///c:/Users/Manas/OneDrive/Documents/trading/data/nse_historical_12m.db), [nse_historical_50_12m.db](file:///c:/Users/Manas/OneDrive/Documents/trading/data/nse_historical_50_12m.db), `reports/phase6_1_*`, and `reports/phase6_2/*` completely unmodified. |
| Do not modify the 4 existing frozen strategies | **`PASS`** | Zero edits to `src/nse_assistant/strategies/*.py` or `src/nse_assistant/`. |
| Use `TRAIN` for discovery, `VALIDATION` for selection, keep `HOLDOUT` untouched | **`PASS`** | Forensics (`10,337` trades) and hypothesis iterations ran strictly on `TRAIN` (`145d`); OOS selection ran on `VALIDATION` (`49d`); `HOLDOUT` (`49d`) was never used for discovery, optimization, or unearned candidate evaluation. |
| Zero look-ahead, full NSE costs, slippage, spread & 5s delay | **`PASS`** | Reused audited `completed_at_ist`, `PositionSizer`, and `NSECostModel` (`0` planned-risk violations across all `56` runs). |
| Disclose survivorship bias & statistical confidence limits | **`PASS`** | `CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT` retained; minimum sample size, PF, DD, bootstrap 95% CI, leave-best-stock-out, and leave-top-5%-trades-out enforced. |
| Report `NO EDGE FOUND` honestly if zero strategies qualify | **`PASS`** | `0` of `56` registry experiments cleared acceptance gates -> **`NO EDGE FOUND`**. |

---

## 2. Executive Summary of Evidence

1. **Trade Forensics (`TRAIN`, `10,337` trades):** Even before statutory taxes, gross expectancy across all frozen strategies, time windows, regimes, and MTF alignments was negative (`-₹19.42` to `-₹58.49/trade`), while micro-targets (`ORB` `0.223%`) sat inside the `~0.31%` round-trip cost + friction hurdle (`33.5%` of all `TARGET` hits still ended net negative or sub-breakeven).
2. **Turnover, Regime & Timeframe Ablations (`E01`–`E11`, `E15`–`E16`):** Shifting to `15m` horizons, requiring `>= 0.9%–1.5%` target distances, filtering out `TRENDING_BEARISH`/`BEARISH_ALIGNED`, and limiting turnover to `<= 1 trade/stock/day` improved `TRAIN` Profit Factor from `0.028–0.245` up to `0.405–0.685`, yet **every candidate still finished net negative on both `TRAIN` and `VALIDATION`**.
3. **Zero-Cost & Two-Sided MIS Controls (`E12Z_*`, `E13`–`E14`):** Zero-cost tests established that raw price alpha itself is absent or statistically indistinguishable from zero (`PF 0.799–1.248`, `95% CI` crossing zero or strictly negative, negative leave-best-stock-out), and enabling symmetric intraday MIS shorting (`E13`, `E14`) also failed (`PF 0.564–0.643`).

---

## 3. Deliverables Index

* [STRATEGY_RESEARCH.md](file:///c:/Users/Manas/OneDrive/Documents/trading/STRATEGY_RESEARCH.md) — Quantitative methodology, statistical gates, root-cause synthesis, and research findings.
* [TRADE_FORENSICS_V2.md](file:///c:/Users/Manas/OneDrive/Documents/trading/TRADE_FORENSICS_V2.md) — Trade-level diagnostics strictly on `TRAIN` (`10,337` trades across exit reason, time-of-day, regime, Nifty direction, MTF alignment, target distance, and score).
* [EXPERIMENT_REGISTRY.csv](file:///c:/Users/Manas/OneDrive/Documents/trading/EXPERIMENT_REGISTRY.csv) — Complete `56`-row registry logging all Phase 6.2 benchmarks and Phase 6.3 hypotheses (including unsuccessful & zero-cost diagnostic runs).
* [STRATEGY_CANDIDATES.md](file:///c:/Users/Manas/OneDrive/Documents/trading/STRATEGY_CANDIDATES.md) — Candidate-by-candidate evaluation scorecard and explicit **`NO EDGE FOUND`** rejection summary.
* Research Scripts & Raw Outputs (`scripts/phase6_3_*.py`, `reports/phase6_3/`).

**Next Decision Required:** With **`NO EDGE FOUND`** across pure intraday 1m/5m/15m cash-equity OHLCV technical signals on Nifty 50 stocks, **Phase 7 remains halted**. Future research—only if desired—would require structurally different alpha sources (e.g., multi-day positional/swing holding horizons where `0.31%` friction amortizes over larger moves, F&O / derivatives structures, or event/orderflow signals) rather than re-tuning intraday cash-equity indicators.
