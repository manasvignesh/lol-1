# Phase 4 — Personalised Capital Management, Risk Intelligence & Position Management

> **Date:** 2026-11-27  
> **Status:** COMPLETE (`30/30` tests passing; simulated reports exported to `reports/phase4/`)  
> **Live Upstox Status:** **BLOCKED** pending user credentials in `.env`; all strategies remain `BLOCKED` from real-money alerts.

---

## 1. Implementation Details

| Component | Path | Responsibility |
| :--- | :--- | :--- |
| **Daily Config & Morning Workflow** | `src/nse_assistant/risk/daily_config.py`, `main.py` | Terminal prompt (`nse-assistant --mode config`), SQLite persistence, safe mid-session updates |
| **Position Sizing Engine** | `src/nse_assistant/risk/sizing.py` | Whole-share sizing bounded by affordability & planned risk after Phase 3 `NSECostModel` charges |
| **Eligibility & Allocation** | `src/nse_assistant/risk/eligibility.py` | Separates technical score from risk eligibility; enforces Phase 3 `QualificationStatus` |
| **Persistent Capital Ledger** | `src/nse_assistant/risk/ledger.py` | Idempotent SQLite WAL ledger (`available`, `reserved`, `deployed`, realized/unrealized P&L, charges) |
| **Position Lifecycle Manager** | `src/nse_assistant/risk/position_manager.py` | Persistent FSM supporting partial fills, changed entry prices, duplicate confirmation guard, restart recovery |
| **Independent RiskAndExitEngine** | `src/nse_assistant/risk/engine.py` | AI-free risk gatekeeper & continuous exit monitor (SL, trailing SL, target, invalidation, max hold, daily loss, EOD) |

---

## 2. Test Evidence (`uv run pytest -v`)

All **30 unit and integration tests** (24 Phase 1–3 regression tests + 6 Phase 4 tests) passed in **`22.95s`**:

* `tests/test_risk_sizing_and_config.py::test_daily_config_persistence_and_safe_mid_session_update` — Verified SQLite persistence & non-retroactive mid-session updates.
* `tests/test_risk_sizing_and_config.py::test_position_sizing_small_large_zero_and_cost_aware` — Verified ₹500 zero-share rejection, cost-aware risk refinement, and ₹10,00,000 sizing.
* `tests/test_risk_engine_and_positions.py::test_blocked_strategy_and_stale_data_and_sector_limits` — Verified `BLOCKED` strategies are rejected in `real_money_alert` mode, `STALE` feeds are rejected, and sector caps hold.
* `tests/test_risk_engine_and_positions.py::test_partial_fill_price_change_duplicate_confirm_and_restart_recovery` — Verified partial fills, entry price changes, idempotent confirmation, SQLite WAL restart recovery, and AI-independent exit monitoring.
* `tests/test_risk_engine_and_positions.py::test_daily_loss_and_consecutive_loss_lockouts` — Verified consecutive-loss lockout and ledger invariant.
* `tests/test_phase4_50_stock_simulation.py::test_50_stock_simulated_session_multiple_configs` — Verified full 50-stock offline simulation under `₹25,000` and `₹5,00,000` configs, EOD closure reminder, ledger invariants, and JSON report export.

---

## 3. Generated Machine-Readable Reports

* `reports/phase4/cfg_25000/daily_capital_ledger.json` & `risk_rejections.json`
* `reports/phase4/cfg_500000/daily_capital_ledger.json` & `risk_rejections.json`

---

## 4. Known Limitations & Remaining Blockers
1. **Live Upstox & Real-Money Alerts (BLOCKED):** No Upstox credentials are configured, and all 4 strategies remain `BLOCKED` until validated on 12 months of real historical NSE data.
2. **Telegram Notification & AI Intelligence Layers:** Scheduled for Phase 5.
