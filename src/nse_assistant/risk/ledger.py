"""Persistent, idempotent daily capital ledger backed by SQLite WAL."""

import sqlite3
from datetime import date, datetime

from pydantic import BaseModel

from nse_assistant.models import IST
from nse_assistant.storage.sqlite_store import SQLiteStore


class LedgerSnapshot(BaseModel):
    """Consistent snapshot of daily capital, P&L, charges, and risk allowance."""

    session_date: date
    opening_capital_inr: float
    available_capital_inr: float
    reserved_capital_inr: float
    deployed_capital_inr: float
    realized_pnl_inr: float
    unrealized_pnl_inr: float
    estimated_charges_inr: float
    realized_charges_inr: float
    remaining_daily_risk_allowance_inr: float
    closing_capital_inr: float


class CapitalLedger:
    """Tracks capital allocation, reservations, and P&L without double-counting."""

    def __init__(
        self,
        store: SQLiteStore,
        session_date: date,
        opening_capital_inr: float,
        max_daily_loss_inr: float,
    ) -> None:
        self.store = store
        self.session_date = session_date
        self.opening_capital_inr = round(opening_capital_inr, 2)
        self.max_daily_loss_inr = round(max_daily_loss_inr, 2)

        self.available_capital_inr = self.opening_capital_inr
        self.reserved_capital_inr = 0.0
        self.deployed_capital_inr = 0.0
        self.realized_pnl_inr = 0.0
        self.unrealized_pnl_inr = 0.0
        self.estimated_charges_inr = 0.0
        self.realized_charges_inr = 0.0
        self._recorded_events: set[str] = set()
        self._load_recorded_events()

    def _load_recorded_events(self) -> None:
        rows = self.store._conn.execute(
            "SELECT event_id FROM capital_ledger_events WHERE session_date = ?",
            (self.session_date.isoformat(),),
        ).fetchall()
        self._recorded_events = {str(r["event_id"]) for r in rows}

    def _record_event(
        self, event_id: str, event_type: str, amount_inr: float, ts_ist: datetime, details: str = ""
    ) -> bool:
        """Persist ledger event idempotently; returns False if duplicate event_id."""
        if event_id in self._recorded_events:
            return False
        try:
            self.store._conn.execute(
                """
                INSERT INTO capital_ledger_events (event_id, session_date, ts_ist, event_type, amount_inr, details)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (event_id, self.session_date.isoformat(), ts_ist.isoformat(), event_type, amount_inr, details),
            )
            self.store._conn.commit()
            self._recorded_events.add(event_id)
            return True
        except sqlite3.IntegrityError:
            self._recorded_events.add(event_id)
            return False

    def reserve(self, position_id: str, amount_inr: float, est_charges_inr: float, ts_ist: datetime) -> bool:
        """Reserve capital for a pending entry; prevents double allocation."""
        amt = round(amount_inr, 2)
        if amt <= 0 or amt > self.available_capital_inr:
            return False
        if not self._record_event(f"reserve:{position_id}", "RESERVE", amt, ts_ist):
            return False
        self.available_capital_inr = round(self.available_capital_inr - amt, 2)
        self.reserved_capital_inr = round(self.reserved_capital_inr + amt, 2)
        self.estimated_charges_inr = round(self.estimated_charges_inr + est_charges_inr, 2)
        return True

    def confirm_entry(
        self,
        position_id: str,
        reserved_inr: float,
        actual_deployed_inr: float,
        ts_ist: datetime,
    ) -> bool:
        """Convert reserved capital into deployed capital, adjusting for partial fills/price changes."""
        res = round(reserved_inr, 2)
        dep = round(actual_deployed_inr, 2)
        diff = round(dep - res, 2)
        if diff > self.available_capital_inr + 0.01:
            return False
        if not self._record_event(f"deploy:{position_id}", "DEPLOY", dep, ts_ist):
            return False
        self.reserved_capital_inr = round(max(0.0, self.reserved_capital_inr - res), 2)
        self.available_capital_inr = round(self.available_capital_inr - diff, 2)
        self.deployed_capital_inr = round(self.deployed_capital_inr + dep, 2)
        return True

    def release_reservation(self, position_id: str, reserved_inr: float, ts_ist: datetime) -> bool:
        """Release unused reservation on expiry, rejection, or cancellation."""
        res = round(reserved_inr, 2)
        if not self._record_event(f"release:{position_id}", "RELEASE", res, ts_ist):
            return False
        self.reserved_capital_inr = round(max(0.0, self.reserved_capital_inr - res), 2)
        self.available_capital_inr = round(self.available_capital_inr + res, 2)
        return True

    def close_position(
        self,
        position_id: str,
        deployed_inr: float,
        net_pnl_inr: float,
        realized_charges_inr: float,
        ts_ist: datetime,
    ) -> bool:
        """Release deployed capital and apply realized net P&L & charges."""
        dep = round(deployed_inr, 2)
        if not self._record_event(f"close:{position_id}", "CLOSE", net_pnl_inr, ts_ist):
            return False
        self.deployed_capital_inr = round(max(0.0, self.deployed_capital_inr - dep), 2)
        self.available_capital_inr = round(self.available_capital_inr + dep + net_pnl_inr, 2)
        self.realized_pnl_inr = round(self.realized_pnl_inr + net_pnl_inr, 2)
        self.realized_charges_inr = round(self.realized_charges_inr + realized_charges_inr, 2)
        return True

    def update_unrealized_pnl(self, unrealized_pnl_inr: float) -> None:
        self.unrealized_pnl_inr = round(unrealized_pnl_inr, 2)

    def remaining_daily_risk_allowance(self) -> float:
        """Remaining loss allowance before daily loss lockout triggers."""
        current_loss = max(0.0, -self.realized_pnl_inr)
        return round(max(0.0, self.max_daily_loss_inr - current_loss), 2)

    def verify_invariant(self) -> bool:
        """Check that available + reserved + deployed == opening + realized_pnl."""
        lhs = self.available_capital_inr + self.reserved_capital_inr + self.deployed_capital_inr
        rhs = self.opening_capital_inr + self.realized_pnl_inr
        return abs(lhs - rhs) <= 0.05

    def snapshot(self) -> LedgerSnapshot:
        return LedgerSnapshot(
            session_date=self.session_date,
            opening_capital_inr=self.opening_capital_inr,
            available_capital_inr=self.available_capital_inr,
            reserved_capital_inr=self.reserved_capital_inr,
            deployed_capital_inr=self.deployed_capital_inr,
            realized_pnl_inr=self.realized_pnl_inr,
            unrealized_pnl_inr=self.unrealized_pnl_inr,
            estimated_charges_inr=self.estimated_charges_inr,
            realized_charges_inr=self.realized_charges_inr,
            remaining_daily_risk_allowance_inr=self.remaining_daily_risk_allowance(),
            closing_capital_inr=round(self.opening_capital_inr + self.realized_pnl_inr, 2),
        )
