# AI Intelligence Architecture & Safety Boundaries

> **Role:** Advisory-only analytical layer (`AntigravityCLIProvider`)  
> **Authority:** Cannot override `RiskAndExitEngine`, widen stop-losses, increase quantity, allocate capital, or promote `BLOCKED` strategies.

---

## 1. Event-Driven Invocation Policy
Hydrogen is **never** called on every tick or across all 50 stocks blindly. It is invoked only when:
1. A candidate passes Phase 2 technical/context/lifecycle checks AND Phase 4 `EligibilityAndAllocationEngine`.
2. Session budget (`max_requests_per_session = 20`, configurable) and per-symbol cooldown (`cooldown_sec = 60.0`) permit.
3. Circuit breaker (`circuit_failure_threshold = 3`, `circuit_cooldown_sec = 300.0`) is closed.

## 2. Input & Output Contracts (`src/nse_assistant/ai/schemas.py`)
* **Input (`MarketIntelligenceInput`):** Sanitized snapshot (symbol, IST timestamp, freshness, recent completed bars, indicators, patterns, S&R, relative volume, MTF alignment, Nifty/sector context, strategy ID & qualification status, entry/SL/target, estimated costs, net R:R, `missing_information`). **Zero Upstox credentials or PII.**
* **Instructions (`prompts/hydrogen_trading_analyst.md`):** Version-controlled prompt enforcing consistency checks, conflict detection, regime suitability, and no-fabrication rules.
* **Output (`HydrogenAssessment`):** Strict JSON (`SUPPORT`, `REJECT`, `INSUFFICIENT_EVIDENCE`), verified by `validate_assessment_facts()` against snapshot numbers to reject hallucinated/unsupported claims.

## 3. Post-AI Revalidation & Outage Continuity (`src/nse_assistant/ai/coordinator.py`)
* After receiving any `SUPPORT` assessment, `EventDrivenIntelligenceCoordinator` independently revalidates freshness (`!= STALE`), signal expiry, current price (`> stop_loss`), and available capital.
* During AI outages, timeouts, or `agy` absence, all 50 stocks continue to be monitored and `RiskAndExitEngine` exit monitoring runs uninterrupted (`advisory_mode="DETERMINISTIC_ONLY"`).
