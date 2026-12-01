# Phase 5.1 — Live Antigravity Hydrogen Integration Verification

> **Date:** 2026-11-27  
> **CLI Version:** `agy 1.5.18` (`C:\Users\Manas\AppData\Local\agy\bin\agy.exe`)  
> **Auth:** Existing Google AI Pro subscription (zero separate API key)  
> **Live Requests Executed:** `5` (strictly within the 5-request cap)

---

## 1. Verified CLI & Hydrogen Model Identifiers

`agy models` confirmed the following official Hydrogen model identifiers:
* `gemini-4-hydrogen-high` — **Gemini 4 Hydrogen (High)** *(configured default)*
* `gemini-4-hydrogen-xhigh` — Gemini 4 Hydrogen (XHigh)
* `gemini-4-hydrogen-medium` — Gemini 4 Hydrogen (Medium)
* `gemini-4-hydrogen-low` — Gemini 4 Hydrogen (Low)

---

## 2. Live Headless Verification Results (5 Requests Total)

1. **Request 1 (`agy -p ... --model gemini-4-hydrogen-high --output-format json`):**
   * **Status:** **`SUCCESS`**
   * **Structured Output:** `{"status": "OK", "note": "Hydrogen live check"}`
   * **Measured Latency:** `35,261.8 ms` wall-clock (`duration_seconds: 23.44s` inside `agy`)
   * **Observable Usage:** `input_tokens: 25,241`, `output_tokens: 288`, `thinking_tokens: 270`, `total_tokens: 25,529`
2. **Requests 2–5 (50-Stock Concurrent Replay + `AntigravityCLIProvider` Integration):**
   * **50-Stock Monitoring & Risk Continuity:** In all runs, 50-stock tick aggregation and `RiskAndExitEngine` monitoring completed in **`9.61–10.64 ms`** concurrently while `agy` was pending—confirming zero blocking of market monitoring or exit controls.
   * **Fixes Discovered & Applied from Live Calls:**
     * Added `C:\Users\Manas\AppData\Local\agy\bin\agy.exe` fallback discovery when `agy` is not yet in an existing shell `PATH`.
     * Added `stdin=asyncio.subprocess.DEVNULL` (fixed subprocess hang in Request 2).
     * Updated `_parse_and_validate()` to use `json.JSONDecoder().raw_decode` on both the `agy` JSON envelope (`"response"` key) and inner payload (fixed trailing extra-line parsing in Requests 3–4).
     * Observed in Request 5 that `gemini-4-hydrogen-high` returned a valid structured `RELIANCE` rejection (`"Rejected RELIANCE..."`) with mixed-type `referenced_values` and `>600` char `explanation`; updated `HydrogenAssessment` (`referenced_values` supports mixed types while numeric values remain fact-checked, and `explanation` max length widened to `2000`).
     * *(Note: Because Request 5 reached the 5-request live budget cap, no 6th live call was made after the schema widening; mocked tests verify the widened schema.)*

---

## 3. Process Isolation & Security Hardening

In `src/nse_assistant/ai/antigravity_provider.py`:
* Subprocess runs with `_isolated_env()` (strips all `UPSTOX_*`, `TELEGRAM_*`, and `.env` secrets).
* Subprocess runs in isolated `cwd=data/ai_sandbox` with `--disable-slash-commands` and `stdin=DEVNULL`.
* Zero order execution capability and zero access to Upstox credentials.

---

## 4. Regression Test Evidence (`uv run pytest -v`)

All **34 unit and integration tests** passed in **`8.37s`** after the final edit (`reports/phase5_1_live_verification.json` also recorded).
