"""Deterministic signal lifecycle state machine and duplicate-signal prevention."""

from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel

from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.strategies.base import TradeDirection


class SignalState(StrEnum):
    """Deterministic lifecycle states for an opportunity signal."""

    DETECTED = "DETECTED"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    QUALIFIED = "QUALIFIED"
    INVALIDATED = "INVALIDATED"
    EXPIRED = "EXPIRED"


class ManagedSignal(BaseModel):
    """Tracked signal with deterministic state transitions."""

    signal_id: str
    candidate: OpportunityCandidate
    state: SignalState
    created_at_ist: datetime
    updated_at_ist: datetime
    state_reason: str = ""


class SignalLifecycleManager:
    """Manages signal transitions, duplicate suppression, expiration, and invalidation."""

    def __init__(
        self,
        cooldown_minutes: int = 15,
        require_confirmation_bar: bool = False,
    ) -> None:
        self.cooldown_minutes = cooldown_minutes
        self.require_confirmation_bar = require_confirmation_bar
        self._active: dict[tuple[str, str], ManagedSignal] = {}
        self._last_closed_at: dict[tuple[str, str], datetime] = {}
        self._history: list[ManagedSignal] = []

    def active_signals(self) -> list[ManagedSignal]:
        """Return currently open (non-terminal) signals."""
        return list(self._active.values())

    def qualified_signals(self) -> list[ManagedSignal]:
        """Return currently qualified signals ready for Phase 3 alerting."""
        return [s for s in self._active.values() if s.state == SignalState.QUALIFIED]

    def history(self) -> list[ManagedSignal]:
        """Return all archived (INVALIDATED / EXPIRED) signals."""
        return list(self._history)

    def submit_candidates(
        self,
        candidates: list[OpportunityCandidate],
        now_ist: datetime,
    ) -> list[ManagedSignal]:
        """Submit ranked candidates; suppresses duplicates and cooldown repeats."""
        newly_promoted: list[ManagedSignal] = []

        for cand in candidates:
            if cand.data_freshness == DataFreshness.STALE:
                continue

            slot = (cand.instrument_key, cand.strategy_id)
            if slot in self._active:
                # Duplicate active setup suppressed
                continue

            last_closed = self._last_closed_at.get(slot)
            if last_closed is not None and (now_ist - last_closed) < timedelta(
                minutes=self.cooldown_minutes
            ):
                continue

            initial_state = (
                SignalState.AWAITING_CONFIRMATION
                if self.require_confirmation_bar
                else SignalState.QUALIFIED
            )
            sig = ManagedSignal(
                signal_id=f"{cand.symbol}:{cand.strategy_id}:{int(cand.detected_at_ist.timestamp())}",
                candidate=cand,
                state=initial_state,
                created_at_ist=now_ist,
                updated_at_ist=now_ist,
                state_reason="Detected on completed bar"
                if initial_state == SignalState.QUALIFIED
                else "Awaiting confirmation bar",
            )
            self._active[slot] = sig
            newly_promoted.append(sig)

        return newly_promoted

    def update_market_state(
        self,
        latest_prices: dict[str, float],
        now_ist: datetime,
        freshness: DataFreshness,
    ) -> list[ManagedSignal]:
        """Advance awaiting signals, expire timed-out signals, and invalidate breached ones."""
        transitioned: list[ManagedSignal] = []

        for slot in list(self._active.keys()):
            sig = self._active[slot]
            cand = sig.candidate

            if now_ist >= cand.expires_at_ist:
                sig.state = SignalState.EXPIRED
                sig.updated_at_ist = now_ist
                sig.state_reason = "Signal expired past TTL"
                self._archive(slot, sig, now_ist)
                transitioned.append(sig)
                continue

            price = latest_prices.get(cand.instrument_key)
            if price is not None:
                breached = (
                    cand.direction == TradeDirection.LONG and price <= cand.invalidation_price
                ) or (
                    cand.direction == TradeDirection.SHORT and price >= cand.invalidation_price
                )
                if breached:
                    sig.state = SignalState.INVALIDATED
                    sig.updated_at_ist = now_ist
                    sig.state_reason = (
                        f"Price {price:.2f} breached invalidation {cand.invalidation_price:.2f}"
                    )
                    self._archive(slot, sig, now_ist)
                    transitioned.append(sig)
                    continue

            if (
                sig.state == SignalState.AWAITING_CONFIRMATION
                and freshness != DataFreshness.STALE
                and now_ist > sig.created_at_ist
            ):
                sig.state = SignalState.QUALIFIED
                sig.updated_at_ist = now_ist
                sig.state_reason = "Confirmed on subsequent completed bar"
                transitioned.append(sig)

        return transitioned

    def _archive(self, slot: tuple[str, str], sig: ManagedSignal, now_ist: datetime) -> None:
        self._active.pop(slot, None)
        self._last_closed_at[slot] = now_ist
        self._history.append(sig)
