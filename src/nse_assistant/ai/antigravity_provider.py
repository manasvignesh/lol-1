"""Antigravity CLI (`agy`) provider adapter with process isolation, circuit breaker, and audit."""

import asyncio
import json
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from nse_assistant.ai.schemas import (
    HydrogenAssessment,
    MarketIntelligenceInput,
    validate_assessment_facts,
)
from nse_assistant.models import IST

_SAFE_ENV_KEYS = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATH",
    "PATHEXT",
    "USERPROFILE",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "PROGRAMDATA",
)


class AntigravityConfig(BaseModel):
    """Configuration for non-blocking, isolated Antigravity CLI (`agy`) inference."""

    cli_binary: str = "agy"
    model: str | None = "gemini-4-hydrogen-high"
    timeout_sec: float = 60.0
    max_requests_per_session: int = 20
    cooldown_sec: float = 60.0
    max_retries: int = 1
    circuit_failure_threshold: int = 3
    circuit_cooldown_sec: float = 300.0
    instructions_path: Path = Path("prompts/hydrogen_trading_analyst.md")
    sandbox_dir: Path = Path("data/ai_sandbox")
    use_sandbox: bool = True
    use_persistent_session: bool = False
    max_session_turns: int = 10


class ProviderError(RuntimeError):
    """Base error for Antigravity provider failures."""


class ProviderUnavailableError(ProviderError):
    """Raised when `agy` CLI is missing or circuit breaker is open."""


class AuthenticationError(ProviderError):
    """Raised when `agy` reports unauthenticated session."""


class QuotaExhaustedError(ProviderError):
    """Raised when `agy` reports quota or rate-limit exhaustion."""


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    m = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", cleaned, flags=re.DOTALL)
    return m.group(1).strip() if m else cleaned


class AntigravityCLIProvider:
    """Non-blocking adapter wrapping `agy -p --output-format json --json-schema`."""

    def __init__(self, config: AntigravityConfig | None = None) -> None:
        self.config = config or AntigravityConfig()
        self.requests_used = 0
        self.total_tokens_used = 0
        self.consecutive_failures = 0
        self.circuit_open_until: float = 0.0
        self.last_unavailable_reason: str | None = None
        self._cache: dict[str, HydrogenAssessment] = {}
        self._last_call_by_symbol: dict[str, float] = {}
        self.audit_logs: list[dict] = []
        self._session_conversation_id: str | None = None
        self._session_turns: int = 0

    @property
    def name(self) -> str:
        return f"antigravity-cli:{self.config.model or 'default'}"

    def resolve_cli_binary(self) -> str | None:
        """Locate `agy` on PATH or in standard Windows `%LOCALAPPDATA%/agy/bin`."""
        found = shutil.which(self.config.cli_binary)
        if found:
            return found
        if self.config.cli_binary == "agy":
            local_app = os.environ.get("LOCALAPPDATA", "")
            if local_app:
                candidate = Path(local_app) / "agy" / "bin" / "agy.exe"
                if candidate.exists():
                    return str(candidate)
        return None

    def is_cli_installed(self) -> bool:
        return self.resolve_cli_binary() is not None

    def is_circuit_open(self) -> bool:
        return time.monotonic() < self.circuit_open_until

    def remaining_budget(self) -> int:
        return max(0, self.config.max_requests_per_session - self.requests_used)

    async def assess_candidate(
        self, snapshot: MarketIntelligenceInput
    ) -> tuple[HydrogenAssessment | None, str | None]:
        """Run non-blocking structured assessment; returns (assessment, error_reason)."""
        if snapshot.snapshot_id in self._cache:
            return self._cache[snapshot.snapshot_id], None

        now_mono = time.monotonic()
        last_sym = self._last_call_by_symbol.get(snapshot.symbol)
        if last_sym is not None and (now_mono - last_sym) < self.config.cooldown_sec:
            return None, f"Cooldown active for {snapshot.symbol}"

        if self.is_circuit_open():
            return None, "Circuit breaker open due to repeated provider failures"

        if self.requests_used >= self.config.max_requests_per_session:
            self.last_unavailable_reason = "Session inference budget exhausted"
            return None, self.last_unavailable_reason

        if not self.is_cli_installed():
            self.last_unavailable_reason = (
                f"Antigravity CLI '{self.config.cli_binary}' not installed on PATH"
            )
            return None, self.last_unavailable_reason

        prompt = self._build_prompt(snapshot)
        schema_str = json.dumps(HydrogenAssessment.model_json_schema())

        last_err: str | None = None
        for _ in range(self.config.max_retries + 1):
            t0 = time.perf_counter()
            try:
                raw_out = await self._invoke_cli(prompt, schema_str)
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                assessment, meta = self._parse_and_validate(raw_out, snapshot)
                self.requests_used += 1
                self.total_tokens_used += int(meta.get("usage", {}).get("total_tokens", 0))
                if self.config.use_persistent_session and meta.get("conversation_id"):
                    self._session_conversation_id = str(meta["conversation_id"])
                    self._session_turns += 1
                    if self._session_turns >= self.config.max_session_turns:
                        self._session_conversation_id = None
                        self._session_turns = 0
                self.consecutive_failures = 0
                self._cache[snapshot.snapshot_id] = assessment
                self._last_call_by_symbol[snapshot.symbol] = time.monotonic()
                self._log_audit(snapshot, assessment, error=None, latency_ms=latency_ms, meta=meta)
                return assessment, None
            except (AuthenticationError, QuotaExhaustedError) as exc:
                self._record_failure(str(exc))
                self._log_audit(snapshot, None, error=str(exc))
                return None, str(exc)
            except Exception as exc:
                last_err = str(exc)

        self._record_failure(last_err or "Unknown AI error")
        self._log_audit(snapshot, None, error=last_err)
        return None, last_err

    def _record_failure(self, reason: str) -> None:
        self.consecutive_failures += 1
        self.last_unavailable_reason = reason
        if self.consecutive_failures >= self.config.circuit_failure_threshold:
            self.circuit_open_until = time.monotonic() + self.config.circuit_cooldown_sec

    def _build_prompt(self, snapshot: MarketIntelligenceInput) -> str:
        instr = ""
        if self.config.instructions_path.exists():
            instr = self.config.instructions_path.read_text(encoding="utf-8")
        return (
            f"{instr}\n\n"
            f"Analyze this NSE intraday candidate snapshot and return ONLY valid JSON matching the schema:\n"
            f"{snapshot.model_dump_json()}"
        )

    def _isolated_env(self) -> dict[str, str]:
        """Build minimal env stripping Upstox/Telegram/broker secrets."""
        return {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}

    async def _invoke_cli(self, prompt: str, schema_str: str) -> str:
        binary = self.resolve_cli_binary() or self.config.cli_binary
        self.config.sandbox_dir.mkdir(parents=True, exist_ok=True)

        cmd = [
            binary,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--json-schema",
            schema_str,
            "--disable-slash-commands",
            "--print-timeout",
            f"{int(self.config.timeout_sec)}s",
        ]
        if self.config.model:
            cmd.extend(["--model", self.config.model])
        if self.config.use_sandbox:
            cmd.append("--sandbox")
        if self.config.use_persistent_session and self._session_conversation_id:
            cmd.extend(["--conversation", self._session_conversation_id])

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.config.sandbox_dir),
            env=self._isolated_env(),
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=self.config.timeout_sec + 5.0
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise TimeoutError(f"Antigravity CLI timed out after {self.config.timeout_sec}s")

        stderr_txt = stderr_b.decode("utf-8", errors="replace").lower()
        stdout_txt = stdout_b.decode("utf-8", errors="replace")

        if "authentication required" in stderr_txt or "not authenticated" in stderr_txt:
            raise AuthenticationError("Antigravity CLI authentication required")
        if "quota" in stderr_txt or "rate limit" in stderr_txt or "429" in stderr_txt:
            raise QuotaExhaustedError("Antigravity CLI quota exhausted")
        if proc.returncode != 0:
            raise ProviderError(f"agy exited with {proc.returncode}: {stderr_txt[:200]}")
        return stdout_txt

    def _parse_and_validate(
        self, raw_stdout: str, snapshot: MarketIntelligenceInput
    ) -> tuple[HydrogenAssessment, dict]:
        try:
            text = raw_stdout.strip()
            envelope = None
            decoder = json.JSONDecoder()
            for idx, ch in enumerate(text):
                if ch == "{":
                    try:
                        obj, _ = decoder.raw_decode(text[idx:])
                        if isinstance(obj, dict):
                            envelope = obj
                            break
                    except json.JSONDecodeError:
                        continue
            if envelope is None:
                envelope = json.loads(text)
            meta = envelope if isinstance(envelope, dict) else {}
            if isinstance(envelope, dict) and envelope.get("structured_output") is not None:
                payload = envelope["structured_output"]
            elif isinstance(envelope, dict) and "response" in envelope:
                payload = envelope["response"]
            elif isinstance(envelope, dict) and "result" in envelope:
                payload = envelope["result"]
            else:
                payload = envelope
            if isinstance(payload, str):
                cleaned_payload = _strip_json_fences(payload)
                p_start = cleaned_payload.find("{")
                if p_start != -1:
                    payload, _ = decoder.raw_decode(cleaned_payload[p_start:])
                else:
                    payload = json.loads(cleaned_payload)
            assessment = HydrogenAssessment.model_validate(payload)
        except Exception as exc:
            raise ValueError(f"Malformed JSON/schema from Hydrogen: {exc}") from exc

        ok, msg = validate_assessment_facts(assessment, snapshot)
        if not ok:
            raise ValueError(f"Factual validation failed: {msg}")
        return assessment, meta

    def _log_audit(
        self,
        snapshot: MarketIntelligenceInput,
        assessment: HydrogenAssessment | None,
        error: str | None,
        latency_ms: float | None = None,
        meta: dict | None = None,
    ) -> None:
        self.audit_logs.append(
            {
                "ts_ist": datetime.now(IST).isoformat(),
                "candidate_id": snapshot.candidate_id,
                "snapshot_id": snapshot.snapshot_id,
                "provider": self.name,
                "latency_ms": latency_ms,
                "usage": (meta or {}).get("usage"),
                "conversation_id": (meta or {}).get("conversation_id"),
                "assessment": assessment.model_dump(mode="json") if assessment else None,
                "error": error,
            }
        )
