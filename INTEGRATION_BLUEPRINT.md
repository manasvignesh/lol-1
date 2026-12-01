# Integration Blueprint: NSE AI Trading Assistant

> **Target Concept / Product:** Personal Self-Hosted NSE AI Trading Assistant  
> **Blueprint Author:** BeenHere Architecture & Integration Intelligence  
> **Status:** ADVISORY BLUEPRINT (Static Interface & License Verified)  
> **Investigation Date:** 2026-11-27  
> **Target Runtimes:** Python 3.12+, SQLite (WAL mode), Upstox API v2, Telegram Bot API

---

## 1. Product Requirements & Architectural Objectives

### 1.1 Core Functional Requirements
1. **Headless Autonomous Operation:** One-command morning startup (IST-aware), continuous monitoring of 50 NSE stocks across 1m/5m/15m timeframes, automatic EOD shutdown, and crash recovery via persistent SQLite state.
2. **Two-Stage Signal & AI Pipeline:** Fast deterministic technical/volume/S&R scanning (`TA-Lib`) feeding shortlisted setups into an LLM multi-signal & news ranker, gated by independent deterministic risk rules.
3. **Telegram Alert & Manual Execution Loop:** Rich entry/exit alerts with position sizing, SL/target, and signal expiration; manual execution on Upstox with confirmation/polling and real-time PnL/trailing-SL tracking.
4. **Backtesting, Paper Mode & Learning:** Realistic NSE brokerage/STT/slippage simulation, live paper mode, walk-forward validation, and EOD AI mistake analysis.

### 1.2 Non-Functional & Operational Constraints
- **Latency Target:** `< 200ms` for deterministic tick-to-bar-to-TA scan; `< 3s` for LLM candidate evaluation (invoked only on pre-filtered setups).
- **Deployment Boundaries:** Personal local Windows/Linux machine or single-user VPS; **no mandatory frontend or web dashboard**.
- **Resilience & Safety:** Independent deterministic risk monitor continues enforcing SL, max daily loss, and EOD reminders even during LLM API outages.

---

## 2. Recommended Reusable Components & Roles

| Component Role | Recommended Upstream Candidate | Language / Runtime | Declared vs Source License | Integration Posture | Verified Interface / Entry Point |
| :--- | :--- | :--- | :--- | :---: | :--- |
| **Broker & Market Data** | `upstox/upstox-python` (or `marketcalls/openalgo`) | Python 3.12+ | `MIT` (OpenAlgo: `AGPL-3.0`) | `ADOPT_AS_DEPENDENCY` | Upstox API v2 REST + MarketDataStreamer WebSocket |
| **Technical Analysis** | `TA-Lib/ta-lib-python` | Python / Cython | `BSD-2-Clause` | `ADOPT_AS_DEPENDENCY` | `talib.RSI`, `talib.MACD`, `talib.ATR`, `talib.CDL*` |
| **Backtesting Engine** | `nautechsystems/nautilus_trader` | Python / Rust | `LGPL-3.0` | `ADOPT_AS_DEPENDENCY` | Event-driven `BacktestEngine` |
| **LLM Multi-Agent Pattern** | `TauricResearch/TradingAgents` | Python (ported pattern) | `Apache-2.0` | `EXTRACT_PATTERN` | Analyst $\rightarrow$ Bull/Bear Debate $\rightarrow$ Risk Judge |
| **Alerting Surface** | `python-telegram-bot` | Python 3.12+ | `LGPL-3.0` | `ADOPT_AS_DEPENDENCY` | Async `Application` + inline confirmation buttons |
| **Rejected for Redistribution** | `polakowo/vectorbt` | Python / Rust | `NOASSERTION` | `AVOID_FOR_REUSE` | Unresolved license (`CRITICAL_BLOCKER` in audit) |

---

## 3. Component Responsibilities & Boundary Definitions

### 3.1 Component 1: Market Data & Broker Adapter (`upstox/upstox-python` or `openalgo`)
- **Assigned Responsibility:** Authenticate with Upstox (TOTP/OAuth), stream live ticks for 50 NSE symbols + Nifty 50/sector indices, fetch historical candles, and query executed orders/positions when confirming manual trades.
- **Explicit Scope Boundary:** MUST NOT contain strategy logic, LLM prompts, or risk-override decisions.
- **Note on Choice:** Use `upstox/upstox-python` (`MIT`) for a 100% headless single-process daemon. Use `marketcalls/openalgo` (`AGPL-3.0`) if you want its built-in multi-broker abstraction and Analyzer/paper-mode server (safe for personal use).

### 3.2 Component 2: Deterministic Scanner & Risk Guardrail Engine (`CUSTOM BUILD`)
- **Assigned Responsibility:**
  - Aggregate ticks into 1m, 5m, and 15m OHLCV bars; detect stale feeds (>10s gap during market hours) and trigger reconnects.
  - Compute `TA-Lib` indicators (RSI, MACD, EMA, VWAP, ATR, candlestick patterns) + S&R + volume spikes + multi-timeframe confirmation.
  - Enforce daily config: capital, risk %, max daily loss, max trades, max simultaneous positions, consecutive-loss lockout, and NSE sector-correlation caps.
- **Explicit Scope Boundary:** Purely deterministic; MUST NEVER call an LLM or block on external AI APIs.

### 3.3 Component 3: AI Intelligence & Post-Trade Learning Layer (`CUSTOM + EXTRACTED`)
- **Assigned Responsibility:**
  - Evaluate *only* shortlisted setups from Component 2 alongside recent NSE news/announcements.
  - Rank competing signals, reject weak/conflicting setups, generate human-readable reasoning, and run EOD mistake analysis.
- **Explicit Scope Boundary:** Advisory only—cannot bypass Component 2's risk limits or position-sizing math.

---

## 4. Proposed Target Architecture

```
                      ┌──────────────────────────────────────────┐
                      │      Telegram Bot (Alerts & Commands)    │
                      │  /start_day  /confirm  /status  /halt    │
                      └────────────────────┬─────────────────────┘
                                           │ Async Bot API (HTTPS)
                                           ▼
┌─────────────────────────────────────────────────────────────────────────────────┐
│                 Headless Orchestrator Daemon (Python 3.12+ / asyncio)           │
│  ┌───────────────────────────┐         ┌─────────────────────────────────────┐  │
│  │  Market & Bar Engine      │────────►│  Deterministic Risk & Funnel Gate   │  │
│  │  - Upstox WS + Reconnect  │         │  - TA-Lib (1m / 5m / 15m) + S&R     │  │
│  │  - Stale-Data Watchdog    │         │  - Daily Loss / Correlation / Cost  │  │
│  └───────────────────────────┘         └─────────────────┬───────────────────┘  │
│                                                          │ Shortlisted Setups   │
│  ┌───────────────────────────┐                           ▼                      │
│  │  SQLite State & Journal   │◄────────┌─────────────────────────────────────┐  │
│  │  - Active Trades & PnL    │         │  AI Intelligence Layer (Circuit-    │  │
│  │  - Crash Recovery & Logs  │         │  Breaker Protected / LiteLLM)       │  │
│  └───────────────────────────┘         └─────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

---

## 5. Interface Boundaries & Data Contracts

### 5.1 Interface 1: Deterministic Scanner $\rightarrow$ AI Ranker
- **Transport / Protocol:** In-process async queue (`asyncio.Queue`) with Pydantic v2 schema.
- **Payload Schema:**
  ```json
  {
    "symbol": "NSE_EQ|INE002A01018",
    "ticker": "RELIANCE",
    "timestamp_ist": "2026-11-27T10:15:00+05:30",
    "timeframes": {
      "1m": {"rsi": 62.4, "vwap_dist_pct": 0.35, "vol_ratio": 2.4},
      "5m": {"ema_trend": "BULLISH", "macd_hist": 1.8},
      "15m": {"regime": "UPTREND", "nearest_resistance": 2985.0}
    },
    "risk_envelope": {
      "suggested_qty": 18,
      "entry_range": [2948.0, 2952.0],
      "stop_loss": 2931.0,
      "target": 2984.0,
      "estimated_charges_inr": 48.50
    }
  }
  ```

---

## 6. Dependency & Runtime Constraints Matrix

| Upstream Component | Declared Runtime | Key Dependencies | Potential Conflicts & Friction |
| :--- | :--- | :--- | :--- |
| `upstox/upstox-python` | Python 3.4+ | `websocket-client`, `urllib3`, `certifi` | Static IP required by Upstox for order management APIs |
| `marketcalls/openalgo` | Python `>=3.12` | `Flask==3.1.3`, `APScheduler==3.11.3`, `duckdb==1.5.5`, `litellm==1.110.1`, `python-telegram-bot==22.8` | Heavy full-stack dependencies if only using headless features |
| `TA-Lib/ta-lib-python` | Python 3.9+ | `numpy`, native `ta-lib` C library | Requires C `ta-lib` binary/wheel on Windows |
| `nautechsystems/nautilus_trader` | Python 3.13–3.15 (or Rust) | Rust native extensions | Steeper learning curve for custom Indian equity fee models |

---

## 7. License Compliance & Legal Risk Matrix

| Component | Source License | Copyleft Tier | Permitted Use Cases | Required Compliance Actions |
| :--- | :--- | :--- | :--- | :--- |
| `upstox/upstox-python` | `MIT` | None | Personal & Commercial | Retain MIT copyright notice |
| `TA-Lib/ta-lib-python` | `BSD-2-Clause` | None | Personal & Commercial | Retain BSD-2-Clause notice |
| `TauricResearch/TradingAgents` | `Apache-2.0` | None | Personal & Commercial | Retain Apache-2.0 notice |
| `nautechsystems/nautilus_trader` | `LGPL-3.0` | Weak Copyleft | Personal & Commercial (dynamic link) | Keep library unmodified or share LGPL modifications |
| `marketcalls/openalgo` | `AGPL-3.0` | Network Copyleft | **Personal Self-Hosted (Safe)** | Full source disclosure only if exposed as a network service to external users |

> *DISCLAIMER: This analysis reflects static heuristic code and manifest inspection. It is not formal legal advice.*

---

## 8. Missing Functionality (Custom Build Scope)

1. **Custom Component 1: Indian NSE Transaction Cost & Slippage Model**
   - **Why It Must Be Built:** Global backtesters do not model NSE equity intraday vs. delivery STT, exchange transaction charges, SEBI turnover fees, stamp duty, and 18% GST on brokerage.
   - **Estimated Complexity:** `Low`
2. **Custom Component 2: Two-Stage Funnel & AI Circuit-Breaker**
   - **Why It Must Be Built:** Prevents 50-stock LLM quota exhaustion and guarantees deterministic risk monitoring continues during AI outages.
   - **Estimated Complexity:** `Moderate`
3. **Custom Component 3: Manual-Execution Telegram Confirmation & Signal TTL**
   - **Why It Must Be Built:** Bridges automated alerts with manual Upstox execution, keeping active PnL and daily trade counts accurate.
   - **Estimated Complexity:** `Moderate`

---

## 9. Implementation Sequence & Phased Roadmap

- **Phase 1 (Foundational Scaffolding):** Set up Python 3.12+ venv, SQLite WAL state store, Upstox WebSocket client, 1m/5m/15m bar aggregator, and stale-data watchdog.
- **Phase 2 (Deterministic Core & Risk Engine):** Integrate `TA-Lib`, S&R/volume filters, NSE transaction cost calculator, and hard daily-loss / correlation / cooldown FSM.
- **Phase 3 (Telegram & Paper Mode):** Wire `python-telegram-bot` alerts (with TTL, cancellation, and `/confirm` loop) and live market paper-trading mode.
- **Phase 4 (AI Intelligence & Backtesting):** Add LLM multi-signal ranker (with circuit-breaker fallback), historical replay / walk-forward validation, and EOD AI mistake-analysis reports.

---

## 10. Validation & Contract Testing Plan

1. **Contract Test 1 (Stale Feed & Reconnect):**
   - *Target Interface:* Upstox WebSocket $\rightarrow$ Bar Aggregator
   - *Verification Method:* Mock WebSocket drop for >10s during simulated market hours.
   - *Success Condition:* Watchdog triggers Telegram health alert, halts new signals, and reconnects with exponential backoff.
2. **Contract Test 2 (AI Outage Risk Continuity):**
   - *Target Interface:* Deterministic Risk Gate $\leftrightarrow$ AI Layer
   - *Verification Method:* Inject HTTP 429/500 from LLM provider while a simulated position hits stop-loss.
   - *Success Condition:* Stop-loss Telegram alert fires within `< 500ms` without waiting on LLM retry.
3. **Contract Test 3 (NSE Cost & Slippage Accuracy):**
   - *Target Interface:* Paper/Backtest Cost Calculator
   - *Verification Method:* Compare simulated net PnL against Upstox brokerage/STT contract note.
   - *Success Condition:* Net PnL matches actual contract note within `±₹2`.

---

## 11. Alternative Architectural Paths & Unresolved Risks

| Architectural Path | Trade-offs | Maintenance Burden | Feasibility Verdict |
| :--- | :--- | :--- | :--- |
| **Path 1: Headless Composite Integration (Recommended)** | Lean Python daemon, zero UI overhead, full control | Low–Moderate | **Recommended** |
| **Path 2: Fork OpenAlgo Full-Stack** | Fastest Upstox + UI out-of-the-box, but carries Flask/React bloat | Moderate | **Viable Fallback** |
| **Path 3: Monolithic Custom Build** | Zero upstream coupling, but 6+ months to build plumbing | High | **Rejected** |

### Unresolved Technical Risks
- *Risk 1:* Upstox API static IP requirement for order management endpoints may require a static-IP VPS or VPN if you later enable order-book polling/execution.
- *Risk 2:* `TA-Lib` C library installation on Windows can fail without prebuilt wheels; test `ta-lib` wheel installation in Phase 1 before writing indicator pipelines.
