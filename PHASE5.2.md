# Phase 5.2 — Hydrogen Intelligence Performance & Reliability Optimisation

> **Date:** 2026-11-27  
> **CLI:** `agy 1.5.18` (`--sandbox --disable-slash-commands --output-format json --json-schema`)  
> **Live Requests Used in Phase 5.2:** `6` (strictly within the 6-request budget)

---

## 1. Root Cause of 25k+ Input Token Consumption & Official CLI Findings
* `agy` injects its full agentic system prompt, built-in tool schemas, and MCP/workspace context on every cold invocation (`~25,968` input tokens).
* Official `agy 1.5.18` flags (`agy --help`) do **not** provide a `--no-tools` or `--bare` flag to strip the ~26k base agent prompt, **but**:
  * `--disable-slash-commands` disables skill/slash-command expansion.
  * `--conversation <id>` enables **prompt-cache hits** (`cache_read_tokens: 25,969` observed in Request 4), cutting wall-clock latency by **`32.4%`** (`43.39s` $\rightarrow$ `29.31s`).
  * `--sandbox` enables OS-level terminal containment restrictions alongside `_isolated_env()` and `cwd=data/ai_sandbox`.

---

## 2. Measured Model Comparison (`reports/phase5_2_benchmark.json`)

Evaluated on identical compact `RELIANCE` snapshots (Requests 1–3) + persistent session `INFY` (Request 4):

| Model / Mode | Wall-Clock Latency | Input Tokens | Cache Read | Thinking Tokens | Output Tokens | Total Tokens | Valid JSON & Facts | Assessment |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `gemini-4-hydrogen-low` (cold) | `43.39s` | `25,968` | `0` | `880` | `1,409` | `27,377` | **Yes** | `REJECT` |
| `gemini-4-hydrogen-medium` (cold) | `39.42s` | `25,969` | `0` | `1,787` | `2,724` | `28,693` | **Yes** | `REJECT` |
| `gemini-4-hydrogen-high` (cold) | `67.92s` | `30,196` | `25,971` | `3,133` | `5,359` | `35,555` | **Yes** | `REJECT` |
| `gemini-4-hydrogen-low` (persistent `--conversation`) | **`29.31s`** | `28,221` | **`25,969`** | `913` | `1,947` | `30,168` | **Yes** | `REJECT` |

### Selected Configuration & Architectural Role
* **Routine Intraday Advisory Review:** **`gemini-4-hydrogen-low`** with `use_persistent_session=True` (`29.31s` warm, `880–913` thinking tokens, identical `REJECT` decision quality to `high` at less than half the latency).
* **Complex Post-Market Research (EOD):** **`gemini-4-hydrogen-high`** (reserved for EOD mistake analysis where `~68s` latency is acceptable).
* **Important Latency Constraint:** Because even warm `agy` calls take `~29.3s`, Hydrogen **must not gate fast 1m breakout/scalp entries**; it is restricted to slower `5m`/`15m` advisory review (`deadline >= 45s`) and EOD post-market analysis.

---

## 3. End-to-End Acceptance Verification (`reports/phase5_2_e2e_verification.json`)

* **Request 6** (after fixing `sector_roc_5` in `validate_assessment_facts()`):
  * `AsyncInferenceQueue` $\rightarrow$ `EventDrivenIntelligenceCoordinator` $\rightarrow$ `AntigravityCLIProvider` (`gemini-4-hydrogen-low`, `--sandbox`)
  * **Result:** `requests_used: 1`, `advisory_mode: "AI_REVIEWED"`, `assessment: "SUPPORT"`, `revalidated_safe: true`, `latency_ms: 35,652.21`, `total_tokens: 27,501`. Zero hallucinated values; all missing snapshot fields accurately reported.

---

## 4. Subscription & Security Boundaries
* **Subscription Terms (`https://antigravity.google/terms`):** Prohibits abuse, disruption, or using the Service to power third-party/external products. Continuous high-frequency polling is avoided via event-driven shortlisting, `max_requests_per_session=20`, and personal-only self-hosted operation.
* **Security Limitations:** `--sandbox` restricts terminal commands, `_isolated_env()` strips `UPSTOX_*`/`TELEGRAM_*` secrets, and `cwd=data/ai_sandbox` isolates workspace files; however, `agy` still reads its own `~/.gemini` user auth/config directory.

---

## 5. Test Evidence (`uv run pytest -v`)
All **36 tests** (34 existing regression tests + 2 new Phase 5.2 queue/deadline/sandbox tests) pass.
