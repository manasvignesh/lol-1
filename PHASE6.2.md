# Phase 6.2 — Backtesting Integrity Repair & Full-Market Revalidation

> **Date:** 2026-12-01  
> **Scope:** Engineering repair of all P0/P1 findings in [FORENSIC_AUDIT.md](file:///c:/Users/Manas/OneDrive/Documents/trading/FORENSIC_AUDIT.md), full 50-stock Nifty 50 + `NSE_INDEX|Nifty 50` 12-month Upstox acquisition, simulator vs. live risk engine reconciliation, and honest unoptimized strategy revalidation.  
> **Real-Money Status:** **DISABLED** (`mode="research_paper"` only; **DO NOT** proceed to Phase 7 until new positive-expectancy strategies pass audited out-of-sample qualification).

---

## 1. Phase 6.2 Acceptance Gate

| # | Gate Criterion | Verdict | Evidence / Verification |
| :-: | :--- | :---: | :--- |
| 1 | Zero 5m/15m look-ahead bias | **`PASS`** | Explicit `CandleBar.completed_at_ist` semantics (`T+1m`/`T+5m`/`T+15m`) enforced in [simulator.py](file:///c:/Users/Manas/OneDrive/Documents/trading/src/nse_assistant/backtest/simulator.py); `3/3` tests pass in [test_no_lookahead_bias.py](file:///c:/Users/Manas/OneDrive/Documents/trading/tests/test_no_lookahead_bias.py). |
| 2 | Simulator uses unified cost-aware `PositionSizer` | **`PASS`** | Legacy simulator sizing replaced with `PositionSizer.calculate_size()` ([sizing.py](file:///c:/Users/Manas/OneDrive/Documents/trading/src/nse_assistant/risk/sizing.py)); double slippage deduction fixed via `friction_included_in_prices=True`; exact parity tested in [test_phase6_2_sizing_splits_reconcile.py](file:///c:/Users/Manas/OneDrive/Documents/trading/tests/test_phase6_2_sizing_splits_reconcile.py). |
| 3 | Zero planned-risk violations on non-gap SL exits | **`PASS`** | `risk_budget_violations = 0` observed across **all 8 runs × all 3 splits** (`train`, `validation`, `holdout`) totaling `>27,000` simulated trades; gap-down SL exits remain un-capped. |
| 4 | Trading-day-aligned train/validation/holdout splits | **`PASS`** | `chronological_split()` partitions solely on `Asia/Kolkata` calendar dates (`145d / 49d / 49d` across all 51 instruments & 3 timeframes) recorded in [split_boundaries.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/split_boundaries.json). |
| 5 | Full 50 Nifty 50 + Nifty 50 index historical acquisition | **`PASS`** | `5,862,182` real Upstox candles across 50 live-resolved constituents + verified `NSE_INDEX\|Nifty 50` in `data/nse_historical_50_12m.db` (`0` duplicates, `0` gaps, `0` unavailable), explicitly labeled `CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT` in [DATA_INTEGRITY_REPORT.md](file:///c:/Users/Manas/OneDrive/Documents/trading/DATA_INTEGRITY_REPORT.md). |
| 6 | Transaction cost model audit passed | **`PASS`** | `NSECostModel` rates verified against post-`2024-10-01` Upstox/NSE schedule with order-level small/capped fixtures in [test_phase6_2_sizing_splits_reconcile.py](file:///c:/Users/Manas/OneDrive/Documents/trading/tests/test_phase6_2_sizing_splits_reconcile.py). |
| 7 | Live risk engine reconciliation passed | **`PASS`** | [risk_reconciliation.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/risk_reconciliation.json) confirms `all_passed: true` (`0.00` diff on `qty`, `reserved_capital`, `planned_risk`, `charges`, `net_pnl`, `available_capital`, `daily_loss`). |
| 8 | All frozen strategies & baselines cleanly revalidated | **`PASS`** | Complete 3-split + benchmark + trade CSV/JSON results in [STRATEGY_VALIDATION_V2.md](file:///c:/Users/Manas/OneDrive/Documents/trading/STRATEGY_VALIDATION_V2.md); `0` strategies passed qualification (`4` frozen strategies + `2` active baselines `FAILED`, `baseline_no_trade` `INCONCLUSIVE`). |
| 9 | All unit and regression tests pass | **`PASS`** | Full suite (`48/48` tests) run and verified green after all Phase 6.2 changes. |
| 10 | Real-money execution remains disabled | **`PASS`** | System stays in `research_paper` mode; Phase 6.1 artifacts (`data/nse_historical_12m.db`, `reports/phase6_1_historical_validation.json`) preserved untouched. |

---

## 2. Deliverable Index

* **Engineering & Audit Docs:**
  * [FORENSIC_FIX_LOG.md](file:///c:/Users/Manas/OneDrive/Documents/trading/FORENSIC_FIX_LOG.md)
  * [BACKTEST_METHODOLOGY_V2.md](file:///c:/Users/Manas/OneDrive/Documents/trading/BACKTEST_METHODOLOGY_V2.md)
  * [DATA_INTEGRITY_REPORT.md](file:///c:/Users/Manas/OneDrive/Documents/trading/DATA_INTEGRITY_REPORT.md)
  * [STRATEGY_VALIDATION_V2.md](file:///c:/Users/Manas/OneDrive/Documents/trading/STRATEGY_VALIDATION_V2.md)
* **Verification Scripts:**
  * [phase6_2_acquire_and_audit.py](file:///c:/Users/Manas/OneDrive/Documents/trading/scripts/phase6_2_acquire_and_audit.py)
  * [phase6_2_revalidate.py](file:///c:/Users/Manas/OneDrive/Documents/trading/scripts/phase6_2_revalidate.py)
* **Machine-Readable Reports (`reports/phase6_2/`):**
  * [dataset_integrity.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/dataset_integrity.json)
  * [split_boundaries.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/split_boundaries.json)
  * [risk_reconciliation.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/risk_reconciliation.json)
  * [benchmark_metrics.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/benchmark_metrics.json)
  * [strategy_comparison.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/strategy_comparison.json)
  * `trades_<strategy_id>.csv` & `.json` (`8` strategies × `2` formats = `16` holdout trade logs)

---

## 3. Recommended Next Step Before Phase 7

Because the backtesting infrastructure is now independently audited, look-ahead free, cost-aware, and reconciled across all 50 Nifty 50 stocks + `NSE_INDEX|Nifty 50`, **do NOT enable Phase 7 live alerts**. Instead, perform a **Phase 6.3 Strategy R&D / Alpha Redesign** cycle strictly on `train` (`2025-12-05..2026-07-09`) and `validation` (`2026-07-10..2026-09-17`), leaving `holdout` (`2026-09-18..2026-11-30`) untouched until a lower-frequency / higher-expectancy candidate clears all objective gates (`PF >= 1.25`, `Max DD <= 15%`, positive lower 95% CI, `walk_forward_positive_ratio >= 0.60`).
