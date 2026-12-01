# Phase 0 — Technical Feasibility & Repository Integration Validation

> **Date:** 2026-11-27  
> **Scope:** Personal, headless, AI-powered NSE intraday trading assistant (50 stocks, Upstox, alert-only / no auto-execution)  
> **Runtime Verified:** Windows 11, `uv` + CPython `3.12.14` (avoiding system `3.14.3` wheel gaps)

---

## 1. Direct Upstox Python SDK vs. OpenAlgo Comparison

| Criterion | Direct `upstox-python-sdk` (`upstox/upstox-python`) | OpenAlgo (`marketcalls/openalgo`) |
| :--- | :--- | :--- |
| **License** | `MIT` (`[VERIFIED-METADATA]`) | `AGPL-3.0` (`[VERIFIED-METADATA]`) |
| **Architecture** | Lean REST + Protobuf WebSocket SDK (`2.31.0`) | Monolithic Flask + React 19 + SocketIO web platform (`app.py`: 1,282 lines, 60 KB) (`[VERIFIED-SOURCE]`) |
| **Dependencies** | Minimal (~10 transitive deps: `websocket-client`, `urllib3`, `protobuf`) (`[VERIFIED-TEST]`) | 100+ pinned deps (`Flask`, `DuckDB`, `SQLAlchemy`, `IPython`, `Jupyter`, `Plotly`, `Kaleido`, `pyngrok`, `agno`, `litellm`) (`[VERIFIED-METADATA]`) |
| **Headless Fit** | **100% headless** single Python process | Forces Flask web server, auth/DB setup, and unused UI routes (`/flow`, `/tools`, `/agent`) |
| **Live & Historical Data** | Native `MarketDataStreamerV3` (Protobuf) + `HistoryV3Api` | Wraps Upstox REST/WS via `broker/upstox/api/data.py` (1,119 lines) (`[VERIFIED-SOURCE]`) |
| **Verdict** | **SELECTED (Adopt directly)** | **REJECTED as runtime dependency** (reference `broker/upstox/api/rate_limiter.py` pattern only) |

---

## 2. Source Interfaces & Dependency Audit (Critical Review of Prior Research)

Correcting assumptions from the initial `IDEA_LANDSCAPE.md` / `INTEGRATION_BLUEPRINT.md`:
1. **`marketcalls/openalgo`:** Previously marked `INTEGRATE`. After inspecting `app.py` and `pyproject.toml`, it is **over-bundled** for a headless, alert-only personal assistant. **Decision:** Use as **architectural reference only** (specifically its Upstox rate-limit/retry handling).
2. **`nautechsystems/nautilus_trader` (`LGPL-3.0`):** Previously recommended for backtesting. Inspecting its README shows it targets Python `3.13–3.15` with a heavy Rust core (`94.0%` Rust). For 50-stock 1m/5m/15m NSE bar replay with custom Indian STT/stamp-duty and Telegram alert-delay simulation, a **~300-line pure-Python event-driven bar engine** guarantees 100% code parity between backtest, paper, and live modes without Rust/FFI complexity. **Decision:** **Do not adopt.**
3. **`polakowo/vectorbt` (`NOASSERTION`):** Unresolved license (`CRITICAL_BLOCKER`) and vectorized-only (poor fit for stateful intraday risk/notification-delay simulation). **Decision:** **Rejected.**
4. **`TauricResearch/TradingAgents` (`Apache-2.0`) & `OpenByteInc/QuantDinger` (`Apache-2.0`):** `TradingAgents` is 99.6% TypeScript (`[VERIFIED-METADATA]`), and `QuantDinger` is a multi-tenant SaaS + PLpgSQL stack. **Decision:** **Architectural reference only** (adopt the Analyst $\rightarrow$ Bull/Bear $\rightarrow$ Risk Judge structured prompt pattern).

---

## 3. Component Reuse vs. Reference Matrix

| Component | Decision | Role | Evidence Tier |
| :--- | :--- | :--- | :--- |
| **`upstox-python-sdk==2.31.0`** (`MIT`) | **Direct Reuse** | `MarketDataStreamerV3` (WS + `auto_reconnect`), `HistoryV3Api` (1m/5m/15m) | `[VERIFIED-TEST]` |
| **`TA-Lib==0.8.3.post1`** (`BSD-2-Clause`) | **Direct Reuse** | RSI, MACD, EMA, ATR, candlestick patterns (`11.00 ms` for 50×3 runs) | `[VERIFIED-TEST]` |
| **`python-telegram-bot==22.8`** (`LGPL-3.0`) | **Direct Reuse** | Async entry/exit/health alerts + `/confirm`, `/status`, `/halt` commands | `[VERIFIED-TEST]` |
| **`pydantic==2.14.4`**, **`httpx==0.28.1`**, **`APScheduler==3.11.3`** | **Direct Reuse** | Typed contracts, local AI HTTP client, IST market-hours lifecycle | `[VERIFIED-TEST]` |
| **`pandas==3.1.1`**, **`numpy==2.5.5`**, **`sqlite3` (stdlib)** | **Direct Reuse** | OHLCV aggregation, bar replay, WAL-mode persistent state & journal | `[VERIFIED-TEST]` |
| **`openalgo` / `TradingAgents` / `QuantDinger`** | **Reference Only** | Rate-limit patterns (`openalgo`), multi-signal prompt schema (`TradingAgents`) | `[VERIFIED-SOURCE]` |

---

## 4. Python Version, Compatibility & Smoke Test Verification

* **Local Environment:** System default is Python `3.14.3`, while `uv` has **CPython `3.12.14`** installed (`[VERIFIED-TEST]`). **Pin `requires-python = ">=3.12,<3.13"`** to avoid Python 3.14 C-extension wheel breakage.
* **Verified Scratch Install & Smoke Test (`[VERIFIED-TEST]`):**
  * Created isolated `uv` venv with Python `3.12.14` and installed all 25 resolved packages (`upstox-python-sdk==2.31.0`, `ta-lib==0.8.3.post1`, `pandas==3.1.1`, `numpy==2.5.5`, `pydantic==2.14.4`, `httpx==0.28.1`, `python-telegram-bot==22.8`, `apscheduler==3.11.3`) with **zero dependency conflicts** in `1.79s`.
  * Verified `MarketDataStreamerV3` exposes `auto_reconnect`, `launch_auto_reconnect`, `decode_protobuf`, `subscribe`, `change_mode`, and `on`.
  * Verified `HistoryV3Api` exposes `get_historical_candle_data`, `get_historical_candle_data1`, and `get_intra_day_candle_data`.
  * Benchmarked 50 stocks × 3 timeframes (150 runs of `RSI`, `MACD`, `EMA`, `ATR`, `CDLENGULFING`): completed in **`11.00 ms`**.

---

## 5. Eliminated Infrastructure & Unnecessary Dependencies

* **No Web Server / Frontend:** Eliminated Flask, React 19, SocketIO, Plotly, Kaleido, and ngrok.
* **No External Database Server:** Replaced Postgres/DuckDB with stdlib **SQLite in WAL mode** (zero-config, crash-safe, single-file).
* **No Paid Cloud AI APIs Required:** `where.exe ollama` confirmed Ollama is not yet on `PATH`; the AI layer will default to local Ollama / llama.cpp OpenAI-compatible HTTP (`http://localhost:11434/v1`) with a **pure deterministic scoring fallback** if no local LLM server is running.

---

## 6. Upstox Historical & Live NSE Market Data Verification

* **Live Streaming (`MarketDataStreamerV3`):** Uses Protobuf over WebSocket. In `ltpc` or `full` mode, 50 NSE stocks + Nifty 50 + sector indices fit comfortably within a single WebSocket connection (note: `full_d30` mode is capped at 50 instruments per connection—use `full` or `ltpc` if subscribing to 50 stocks + indices simultaneously).
* **Historical & Intraday Candles (`HistoryV3Api`):** Supports `1minute`, `5minute`, and `15minute` intervals for `NSE_EQ|...` and `NSE_INDEX|...` from January 2022 onward (max 1 month per request for 1–15m intervals, requiring simple month-chunked fetching for multi-month backtests).
* **Token Lifecycle:** Upstox access tokens expire daily (03:30 AM IST); morning startup must handle OAuth/TOTP token refresh or prompt via Telegram before 09:00 IST.

---

## 7. Provider-Independent AI Intelligence Interface

```python
class IntelligenceProvider(Protocol):
    async def evaluate_setup(self, candidate: SetupCandidate, news: list[NewsItem]) -> AIDecision: ...
    async def analyze_eod_trades(self, trades: list[ClosedTrade]) -> EODReview: ...
```

* **Backends (Priority Order):**
  1. `LocalOpenAICompatProvider` (Ollama / llama.cpp / LM Studio on `localhost`, `$0` cost).
  2. `DeterministicFallbackProvider` (weighted multi-factor TA + volume + MTF score, `$0` cost, `<1ms`, activates automatically on AI timeout/outage/quota).
  3. Optional external OpenAI-compatible provider (disabled by default).
* **Two-Stage Funnel:** Deterministic scanner filters 50 stocks $\rightarrow$ top 1–3 candidates $\rightarrow$ `IntelligenceProvider` (bounded latency & compute).

---

## 8. Independent Deterministic Risk & Exit Monitor

The `RiskAndExitEngine` runs on every tick/bar close in the main `asyncio` loop with **zero dependency on `IntelligenceProvider`**:
* Enforces daily capital, risk % per trade, max daily loss, max daily trades, max simultaneous positions, consecutive-loss cooldown, and NSE sector correlation caps.
* Monitors active (confirmed/paper) trades for stop-loss hit, target hit, trailing-SL step-up, and EOD square-off reminders (15:10–15:20 IST) even if AI is offline.
* Stale-data watchdog (>10s tick gap during 09:15–15:30 IST) halts new entry alerts immediately and notifies via Telegram.

---

## 9. Realistic Paper-Trading & Backtesting Acceptance Criteria

All backtests and paper trades must pass using the **same** `ExecutionSimulator` and `NSECostModel`:
1. **Indian Intraday Equity Charges:** Brokerage (₹20/order or 0.03% cap), STT (0.025% on sell side), NSE txn charge (~0.00297%), SEBI turnover fee (₹10/crore), stamp duty (0.003% on buy side), and 18% GST on brokerage + txn/SEBI fees.
2. **Slippage & Notification Delay:** Simulated entry occurs at `next_bar_open + adverse_slippage (0.05%–0.10%)` *plus* configurable human-execution delay (e.g., `5–15 seconds` after Telegram alert dispatch) to reflect manual Upstox execution.
3. **Acceptance Gates Before Live Alerts:**
   * Walk-forward out-of-sample net Profit Factor `> 1.30` after all Indian charges & slippage.
   * Max drawdown `< 10%` of allocated trading capital across $\ge 6$ months of 1m/5m/15m NSE data.
   * Zero missed SL/EOD exits or unhandled exceptions during 5 consecutive full-day live market paper-trading sessions.

---

## 10. Final Dependency Selection, Repository Structure & Phased Plan

### Final `pyproject.toml` Core Dependencies (`requires-python = ">=3.12,<3.13"`)
`upstox-python-sdk==2.31.0`, `ta-lib==0.8.3.post1`, `pandas==3.1.1`, `numpy==2.5.5`, `pydantic==2.14.4`, `httpx==0.28.1`, `python-telegram-bot==22.8`, `apscheduler==3.11.3` (+ `pytest` for dev).

### Proposed Repository Structure
```text
trading/
├── pyproject.toml
├── config/
│   ├── settings.yaml          # Capital, risk %, trading hours, mode (paper/live_alert)
│   └── universe_nse50.yaml    # 50 NSE instrument keys + sector tags
├── src/nse_assistant/
│   ├── main.py                # One-command IST daemon + APScheduler lifecycle
│   ├── market/                # Upstox WS v3, HistoryV3Api, 1m/5m/15m bar aggregator, watchdog
│   ├── analysis/              # TA-Lib indicators, S&R, volume spikes, MTF & false-breakout filter
│   ├── risk/                  # Independent FSM, position sizing, NSECostModel, correlation & SL/EOD monitor
│   ├── ai/                    # IntelligenceProvider protocol, LocalOllama/OpenAI-compat, DeterministicFallback
│   ├── alerts/                # Telegram bot (/confirm, /skip, /status, /halt) + TTL/cancellation
│   ├── sim/                   # Event-driven bar replay, slippage/delay sim, walk-forward runner
│   └── storage/               # SQLite WAL state store, crash recovery, EOD journal & reports
└── tests/                     # Contract tests (stale feed, AI outage, NSE cost accuracy)
```

### Phased Implementation Plan
* **Phase 1 (Data & Lifecycle):** `pyproject.toml` (`uv`, Python 3.12), SQLite WAL store, `upstox-python-sdk` `MarketDataStreamerV3` + `HistoryV3Api`, 1m/5m/15m aggregator, stale-data watchdog.
* **Phase 2 (Deterministic Core & Risk):** `TA-Lib` scanner, S&R/volume/MTF filters, `NSECostModel`, and independent `RiskAndExitEngine`.
* **Phase 3 (Paper Mode & Telegram):** Telegram alert cards, signal TTL/cancellation, `/confirm` loop, and live paper-trading validation (5-day soak test).
* **Phase 4 (Backtesting, Walk-Forward & Local AI):** Historical replay with slippage/delay, walk-forward validation, and `IntelligenceProvider` (local LLM + deterministic fallback + EOD mistake analysis).
