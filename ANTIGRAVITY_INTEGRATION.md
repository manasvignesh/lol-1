# Antigravity Hydrogen Integration (Phase 5A/5.1 Verification & Adapter)

> **Date:** 2026-11-27  
> **CLI Version:** `agy 1.5.18` (`C:\Users\Manas\AppData\Local\agy\bin\agy.exe`)  
> **Status:** **AUTHENTICATED & VERIFIED** via existing Google AI Pro account (zero separate API key)

---

## 1. Verified Model Identifiers (`agy models`)
* `gemini-4-hydrogen-high` — Gemini 4 Hydrogen (High) *(default in `AntigravityConfig`)*
* `gemini-4-hydrogen-xhigh`, `gemini-4-hydrogen-medium`, `gemini-4-hydrogen-low`

## 2. Verified Headless CLI Behavior & Measurements
* Headless invocation: `agy -p <prompt> --output-format json --json-schema <schema> --disable-slash-commands --print-timeout 60s --model gemini-4-hydrogen-high`
* Envelope format: `{"conversation_id": ..., "status": "SUCCESS", "response": "...", "duration_seconds": 23.44, "usage": {"input_tokens": 25241, "output_tokens": 288, "thinking_tokens": 270, "total_tokens": 25529}}`
* Cold-start wall-clock latency: `35.26s` (non-blocking `asyncio` subprocess ensures 50-stock monitoring completes in `~10 ms` without waiting).

## 3. Process Isolation
* `AntigravityCLIProvider` strips all `UPSTOX_*` and `TELEGRAM_*` env vars, passes `stdin=DEVNULL`, and executes inside `data/ai_sandbox`.
