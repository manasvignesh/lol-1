# Phase 3 — Historical Backtesting, Strategy Validation & Performance Evaluation

> **Date:** 2026-11-27  
> **Status:** Infrastructure COMPLETE (`24/24` tests passing); Real Historical Strategy Validation **BLOCKED** pending Upstox credentials

---

## 1. Deliverables Created

| Deliverable | Path | Purpose |
| :--- | :--- | :--- |
| **Indian Cost Model** | `src/nse_assistant/backtest/costs.py` | Date-aware Upstox/NSE equity intraday charges (brokerage, STT, NSE txn, SEBI, IPFT, stamp duty, 18% GST) + slippage/spread |
| **Historical Downloader & Audit** | `src/nse_assistant/backtest/historical_data.py` | Resumable 12-month Upstox `HistoryV3Api` downloader + duplicate/gap/corporate-action jump audit + survivorship bias disclosure |
| **Event-Driven Backtester** | `src/nse_assistant/backtest/simulator.py` | Chronological simulator reusing Phase 2 `AnalysisPipeline`, reaction delays (`1..60s`), gap-SL, conservative ambiguous-bar SL, EOD close |
| **Statistical Validation & Qualification** | `src/nse_assistant/backtest/validation.py` | Full metrics (Sharpe, Sortino, PF, DD, daily/monthly), chronological splits, bootstrap CI, Monte Carlo DD, qualification gates |
| **Baselines & Reproducible CLI** | `src/nse_assistant/backtest/baselines.py`, `cli.py` | `NoTrade`, `EMACrossover`, `OpeningMomentum` baselines + `nse-backtest` CLI exporting JSON trade logs & comparison |
| **Methodology & Validation Reports** | `BACKTEST_METHODOLOGY.md`, `STRATEGY_VALIDATION.md`, `reports/phase3/` | Formal methodology, frozen thresholds, explicit `BLOCKED` status, and machine-readable fixture trade logs |

---

## 2. Test Evidence (`uv run pytest -v`)

All **24 unit and integration tests** (19 Phase 1–2 regression tests + 5 new Phase 3 tests) passed in **`14.46s`**:

* `tests/test_backtest_costs_and_integrity.py::test_indian_cost_model_matches_manual_calculation` — Verified exact ₹83.56 statutory/brokerage charges and net P&L on ₹1,00,000 buy / ₹1,01,000 sell.
* `tests/test_backtest_costs_and_integrity.py::test_historical_data_integrity_and_resumable_download` — Verified duplicate detection, missing-bar detection, >18% discontinuity flagging, survivorship bias warning, and resumable SQLite state.
* `tests/test_backtest_simulator.py::test_ambiguous_candle_and_gap_through_sl_and_delay_sensitivity` — Verified `STOP_LOSS_AMBIGUOUS`, `STOP_LOSS_GAP`, and `60s` vs `1s` reaction delay fill degradation.
* `tests/test_backtest_simulator.py::test_insufficient_capital_and_eod_closure_and_reproducibility` — Verified capital guard, forced `15:20 IST` `EOD_CLOSE`, and bit-exact reproducibility.
* `tests/test_backtest_simulator.py::test_chronological_split_and_qualification_framework` — Verified strict chronological train/val/holdout isolation and `BLOCKED` / `INCONCLUSIVE` / `PASSED` classification rules.

---

## 3. CLI & Machine-Readable Reports Verified

Ran `uv run nse-backtest --use-fixture --output-dir reports/phase3`:
* Exported `reports/phase3/strategy_comparison.json` and `reports/phase3/trades_*.json` for all 4 strategies + 3 baselines.
* All 7 strategies were honestly classified **`BLOCKED`** because no real Upstox historical data is present.

---

## 4. Remaining Blockers
1. **12-Month Historical NSE Data (BLOCKED):** Requires Upstox API credentials in `.env` and `uv run nse-backtest --fetch-history`.
2. **Real-Money Alerts / Live Execution:** Disabled by design; strategies remain unvalidated until real historical evaluation completes.
