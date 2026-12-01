"""Persistent position lifecycle supporting partial fills, price changes, and restart recovery."""

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel

from nse_assistant.backtest.costs import NSECostModel
from nse_assistant.models import IST
from nse_assistant.risk.ledger import CapitalLedger
from nse_assistant.storage.sqlite_store import SQLiteStore


class PositionState(StrEnum):
    CANDIDATE_GENERATED = "CANDIDATE_GENERATED"
    RISK_APPROVED = "RISK_APPROVED"
    RISK_REJECTED = "RISK_REJECTED"
    CAPITAL_RESERVED = "CAPITAL_RESERVED"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    ENTRY_CONFIRMED = "ENTRY_CONFIRMED"
    ACTIVE = "ACTIVE"
    EXIT_DETECTED = "EXIT_DETECTED"
    EXIT_CONFIRMED = "EXIT_CONFIRMED"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


class ManagedPosition(BaseModel):
    """Persistent position tracking proposed vs actual confirmed entry/exit values."""

    position_id: str
    session_date: date
    instrument_key: str
    symbol: str
    strategy_id: str
    sector: str
    state: PositionState
    signal_tier: str

    proposed_entry_price: float
    proposed_qty: int
    proposed_stop_loss: float
    proposed_target: float
    trailing_stop_loss: float | None = None
    reserved_capital_inr: float = 0.0
    planned_risk_inr: float = 0.0
    reservation_expires_at_ist: datetime
    max_hold_until_ist: datetime | None = None

    confirmed_entry_price: float | None = None
    confirmed_qty: int = 0
    deployed_capital_inr: float = 0.0
    entry_confirmed_at_ist: datetime | None = None

    exit_reason: str | None = None
    confirmed_exit_price: float | None = None
    exit_confirmed_at_ist: datetime | None = None
    realized_gross_pnl_inr: float = 0.0
    realized_net_pnl_inr: float = 0.0
    realized_charges_inr: float = 0.0
    notes: str = ""


class PositionManager:
    """Manages persistent position transitions synchronized with CapitalLedger."""

    def __init__(
        self,
        store: SQLiteStore,
        ledger: CapitalLedger,
        cost_model: NSECostModel | None = None,
    ) -> None:
        self.store = store
        self.ledger = ledger
        self.cost_model = cost_model or NSECostModel()
        self._positions: dict[str, ManagedPosition] = {}

    def persist(self, pos: ManagedPosition, now_ist: datetime) -> None:
        self._positions[pos.position_id] = pos
        self.store._conn.execute(
            """
            INSERT INTO positions (
                position_id, session_date, instrument_key, symbol, strategy_id, state, payload_json, updated_at_ist
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(position_id) DO UPDATE SET
                state=excluded.state,
                payload_json=excluded.payload_json,
                updated_at_ist=excluded.updated_at_ist
            """,
            (
                pos.position_id,
                pos.session_date.isoformat(),
                pos.instrument_key,
                pos.symbol,
                pos.strategy_id,
                pos.state.value,
                pos.model_dump_json(),
                now_ist.isoformat(),
            ),
        )
        self.store._conn.commit()

    def load_session_positions(self, session_date: date) -> list[ManagedPosition]:
        """Recover all positions for `session_date` after restart and rebuild ledger."""
        rows = self.store._conn.execute(
            "SELECT payload_json FROM positions WHERE session_date = ? ORDER BY updated_at_ist",
            (session_date.isoformat(),),
        ).fetchall()
        loaded = [ManagedPosition.model_validate_json(r["payload_json"]) for r in rows]
        self._positions = {p.position_id: p for p in loaded}
        self._rebuild_ledger_from_positions()
        return loaded

    def _rebuild_ledger_from_positions(self) -> None:
        """Reconstruct deterministic ledger balances from persisted positions."""
        self.ledger.available_capital_inr = self.ledger.opening_capital_inr
        self.ledger.reserved_capital_inr = 0.0
        self.ledger.deployed_capital_inr = 0.0
        self.ledger.realized_pnl_inr = 0.0
        self.ledger.realized_charges_inr = 0.0

        for p in self._positions.values():
            if p.state in (PositionState.CAPITAL_RESERVED, PositionState.AWAITING_CONFIRMATION):
                self.ledger.available_capital_inr = round(
                    self.ledger.available_capital_inr - p.reserved_capital_inr, 2
                )
                self.ledger.reserved_capital_inr = round(
                    self.ledger.reserved_capital_inr + p.reserved_capital_inr, 2
                )
            elif p.state in (
                PositionState.ENTRY_CONFIRMED,
                PositionState.ACTIVE,
                PositionState.EXIT_DETECTED,
            ):
                self.ledger.available_capital_inr = round(
                    self.ledger.available_capital_inr - p.deployed_capital_inr, 2
                )
                self.ledger.deployed_capital_inr = round(
                    self.ledger.deployed_capital_inr + p.deployed_capital_inr, 2
                )
            elif p.state == PositionState.CLOSED:
                self.ledger.realized_pnl_inr = round(
                    self.ledger.realized_pnl_inr + p.realized_net_pnl_inr, 2
                )
                self.ledger.available_capital_inr = round(
                    self.ledger.available_capital_inr + p.realized_net_pnl_inr, 2
                )
                self.ledger.realized_charges_inr = round(
                    self.ledger.realized_charges_inr + p.realized_charges_inr, 2
                )

    def all_positions(self) -> list[ManagedPosition]:
        return list(self._positions.values())

    def active_positions(self) -> list[ManagedPosition]:
        return [
            p
            for p in self._positions.values()
            if p.state in (PositionState.ENTRY_CONFIRMED, PositionState.ACTIVE, PositionState.EXIT_DETECTED)
        ]

    def open_or_reserved_positions(self) -> list[ManagedPosition]:
        return [
            p
            for p in self._positions.values()
            if p.state
            in (
                PositionState.CAPITAL_RESERVED,
                PositionState.AWAITING_CONFIRMATION,
                PositionState.ENTRY_CONFIRMED,
                PositionState.ACTIVE,
                PositionState.EXIT_DETECTED,
            )
        ]

    def confirm_entry(
        self,
        position_id: str,
        *,
        actual_entry_price: float,
        actual_qty: int,
        now_ist: datetime,
    ) -> ManagedPosition:
        """Confirm execution (supports partial fills & changed entry prices; idempotent)."""
        pos = self._positions[position_id]
        if pos.state in (PositionState.ENTRY_CONFIRMED, PositionState.ACTIVE, PositionState.CLOSED):
            return pos  # Duplicate confirmation ignored
        if pos.state not in (PositionState.CAPITAL_RESERVED, PositionState.AWAITING_CONFIRMATION):
            raise ValueError(f"Cannot confirm entry from state {pos.state}")
        if actual_qty <= 0 or actual_qty > pos.proposed_qty:
            raise ValueError(f"Invalid confirmed_qty={actual_qty} (proposed={pos.proposed_qty})")

        deployed = round(actual_qty * actual_entry_price, 2)
        if not self.ledger.confirm_entry(position_id, pos.reserved_capital_inr, deployed, now_ist):
            raise RuntimeError("Insufficient available capital for changed entry price.")

        pos.confirmed_entry_price = actual_entry_price
        pos.confirmed_qty = actual_qty
        pos.deployed_capital_inr = deployed
        pos.entry_confirmed_at_ist = now_ist
        pos.state = PositionState.ACTIVE
        pos.notes = (
            f"Partial fill ({actual_qty}/{pos.proposed_qty})"
            if actual_qty < pos.proposed_qty
            else "Entry confirmed"
        )
        self.persist(pos, now_ist)
        return pos

    def cancel_or_reject_entry(
        self, position_id: str, reason: str, now_ist: datetime
    ) -> ManagedPosition:
        """Cancel awaiting reservation and release capital back to available."""
        pos = self._positions[position_id]
        if pos.state in (PositionState.CANCELLED, PositionState.CLOSED):
            return pos
        if pos.state in (PositionState.CAPITAL_RESERVED, PositionState.AWAITING_CONFIRMATION):
            self.ledger.release_reservation(position_id, pos.reserved_capital_inr, now_ist)
        pos.state = PositionState.CANCELLED
        pos.notes = reason
        self.persist(pos, now_ist)
        return pos

    def confirm_exit(
        self,
        position_id: str,
        *,
        actual_exit_price: float,
        exit_reason: str,
        now_ist: datetime,
    ) -> ManagedPosition:
        """Confirm exit, compute realized Indian charges & net P&L, and update ledger."""
        pos = self._positions[position_id]
        if pos.state == PositionState.CLOSED:
            return pos
        if pos.confirmed_entry_price is None or pos.confirmed_qty <= 0:
            raise ValueError("Cannot close position without confirmed entry.")

        costs = self.cost_model.calculate_round_trip(
            trade_date=now_ist.date(),
            qty=pos.confirmed_qty,
            entry_price=pos.confirmed_entry_price,
            exit_price=actual_exit_price,
        )
        self.ledger.close_position(
            position_id,
            pos.deployed_capital_inr,
            costs.net_pnl,
            costs.total_statutory_and_brokerage,
            now_ist,
        )
        pos.confirmed_exit_price = actual_exit_price
        pos.exit_confirmed_at_ist = now_ist
        pos.exit_reason = exit_reason
        pos.realized_gross_pnl_inr = costs.gross_pnl
        pos.realized_net_pnl_inr = costs.net_pnl
        pos.realized_charges_inr = costs.total_statutory_and_brokerage
        pos.state = PositionState.CLOSED
        self.persist(pos, now_ist)
        return pos
