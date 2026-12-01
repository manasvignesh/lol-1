# Risk Management & Position Lifecycle Architecture

> **Scope:** Personal NSE Cash Equity Intraday (Zero Leverage, Zero Auto-Execution)  
> **AI Independence:** `RiskAndExitEngine` has **zero** dependency on any AI provider and cannot be overridden by future LLM reasoning.

---

## 1. Daily Configuration Workflow (`src/nse_assistant/risk/daily_config.py`)
1. Run `uv run nse-assistant --mode config` before `09:15 IST`.
2. Specify:
   * Available daily capital (INR)
   * Max risk per trade (`%`)
   * Max daily loss (`%` or INR)
   * Max simultaneous positions, max daily trades, max consecutive losses
   * Mode (`research_paper` vs `real_money_alert`)
3. Persisted in SQLite WAL (`daily_configs`). Mid-session updates via `DailyConfigManager.update_mid_session()` affect forward-looking limits only and **never** retroactively alter recorded trade history.

## 2. Deterministic Cost-Aware Position Sizing (`src/nse_assistant/risk/sizing.py`)
* Reuses Phase 3's `NSECostModel` (Upstox brokerage + STT + NSE txn + SEBI + IPFT + stamp duty + 18% GST) plus slippage and half-spread.
* Whole-share `qty` must simultaneously satisfy:
  1. `qty * effective_entry + entry_charges <= available_capital_inr`
  2. `qty * (effective_entry - stop_loss) + round_trip_charges <= risk_budget_inr`
* Rejects with `qty=0` if no whole share fits both constraints.
* **Planned vs. Actual Risk Disclosure:** Stop-loss execution is **not guaranteed**; overnight/intraday gaps or illiquidity can cause actual losses to exceed planned risk.

## 3. Eligibility vs. Technical Score (`src/nse_assistant/risk/eligibility.py`)
* Technical `ranking_score` is kept strictly separate from `EligibilityDecision`.
* A high technical score **never** overrides:
  * Strategy qualification (`BLOCKED` / `FAILED` / `INCONCLUSIVE` strategies are **rejected** in `real_money_alert` mode and permitted **only** in `research_paper` mode as `RESEARCH_SIMULATION`).
  * Daily loss lockout, consecutive-loss lockout, overtrading cap, duplicate symbol, sector correlation cap, aggregate portfolio risk cap, or `STALE` feed protection.

## 4. Persistent Position Lifecycle (`src/nse_assistant/risk/position_manager.py`)
```text
CANDIDATE_GENERATED ─► RISK_APPROVED / RISK_REJECTED
                            │
                            ▼
                    CAPITAL_RESERVED ─► AWAITING_CONFIRMATION
                                              │
          ┌───────────────────────────────────┴────────────────────────┐
          ▼ (reject / expire / timeout)                                ▼ (manual/sim confirm)
      CANCELLED                                                 ENTRY_CONFIRMED ─► ACTIVE
                                                                                      │
                                                                                      ▼
                                                                               EXIT_DETECTED ─► EXIT_CONFIRMED ─► CLOSED
```
* **Never assumes notification = execution.**
* Tracks `proposed_*` vs `confirmed_*` prices & quantities separately, supporting partial fills and changed entry prices while keeping `CapitalLedger` invariant (`available + reserved + deployed == opening + realized_pnl`) exact.
