"""Independent, AI-free RiskAndExitEngine for eligibility, reservation, and exit monitoring."""

import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel

from nse_assistant.analysis.ranker import OpportunityCandidate
from nse_assistant.backtest.costs import NSECostModel
from nse_assistant.backtest.validation import QualificationStatus
from nse_assistant.risk.daily_config import DailyConfigManager, DailyTradingConfig
from nse_assistant.risk.eligibility import EligibilityAndAllocationEngine, EligibilityDecision
from nse_assistant.risk.ledger import CapitalLedger
from nse_assistant.risk.position_manager import ManagedPosition, PositionManager, PositionState
from nse_assistant.storage.sqlite_store import SQLiteStore


class ExitAlertEvent(BaseModel):
    """Deterministic exit or EOD reminder event (never sends real orders to Upstox)."""

    position_id: str
    symbol: str
    instrument_key: str
    trigger_reason: str
    trigger_price: float
    ts_ist: datetime
    note: str = ""


class RiskAndExitEngine:
    """AI-independent risk gatekeeper, capital allocator, and continuous exit monitor."""

    def __init__(
        self,
        store: SQLiteStore,
        config: DailyTradingConfig,
        strategy_statuses: dict[str, QualificationStatus] | None = None,
        trailing_sl_activate_pct: float = 0.8,
        trailing_sl_distance_pct: float = 0.5,
        max_hold_minutes: int = 120,
    ) -> None:
        self.store = store
        self.config = config
        self.config_manager = DailyConfigManager(store)
        self.config_manager.save(config)

        # Default: all Phase 2 strategies are BLOCKED per Phase 3 until real validation passes
        self.strategy_statuses: dict[str, QualificationStatus] = strategy_statuses or {}
        self.cost_model = NSECostModel()
        self.ledger = CapitalLedger(
            store=store,
            session_date=config.session_date,
            opening_capital_inr=config.daily_capital_inr,
            max_daily_loss_inr=config.effective_max_daily_loss_inr(),
        )
        self.positions = PositionManager(store, self.ledger, self.cost_model)
        self.positions.load_session_positions(config.session_date)
        self.eligibility = EligibilityAndAllocationEngine()

        self.trailing_sl_activate_pct = trailing_sl_activate_pct
        self.trailing_sl_distance_pct = trailing_sl_distance_pct
        self.max_hold_minutes = max_hold_minutes
        self.emergency_halted = False
        self.rejections: list[dict] = []

    def suspend_signals(self, reason: str, now_ist: datetime) -> None:
        """Activate emergency signal suspension (exit monitoring continues)."""
        self.emergency_halted = True
        self.store.log_health_event(now_ist, "EMERGENCY_HALT", reason)

    def _consecutive_losses(self) -> int:
        closed = [p for p in self.positions.all_positions() if p.state == PositionState.CLOSED]
        closed.sort(key=lambda p: p.exit_confirmed_at_ist or p.reservation_expires_at_ist)
        streak = 0
        for p in reversed(closed):
            if p.realized_net_pnl_inr <= 0:
                streak += 1
            else:
                break
        return streak

    def _daily_trades_count(self) -> int:
        return sum(
            1
            for p in self.positions.all_positions()
            if p.state
            in (
                PositionState.CAPITAL_RESERVED,
                PositionState.AWAITING_CONFIRMATION,
                PositionState.ENTRY_CONFIRMED,
                PositionState.ACTIVE,
                PositionState.EXIT_DETECTED,
                PositionState.CLOSED,
            )
        )

    def evaluate_and_reserve(
        self, candidate: OpportunityCandidate, now_ist: datetime
    ) -> tuple[EligibilityDecision, ManagedPosition | None]:
        """Evaluate candidate against all risk rules and reserve capital if eligible."""
        open_res = self.positions.open_or_reserved_positions()
        open_keys = {p.instrument_key for p in open_res}
        sector_counts: dict[str, int] = defaultdict(int)
        open_risk = 0.0
        for p in open_res:
            sector_counts[p.sector] += 1
            open_risk += p.planned_risk_inr

        strat_status = self.strategy_statuses.get(
            candidate.strategy_id, QualificationStatus.BLOCKED
        )

        decision = self.eligibility.evaluate(
            candidate,
            config=self.config,
            strategy_status=strat_status,
            available_capital_inr=self.ledger.available_capital_inr,
            open_positions_count=len(open_res),
            open_instrument_keys=open_keys,
            open_sector_counts=dict(sector_counts),
            total_open_planned_risk_inr=open_risk,
            daily_trades_taken=self._daily_trades_count(),
            consecutive_losses=self._consecutive_losses(),
            realized_daily_pnl_inr=self.ledger.realized_pnl_inr,
            emergency_halted=self.emergency_halted,
            now_ist=now_ist,
        )

        if not decision.eligible or decision.sizing is None:
            self._record_rejection(candidate, decision.rejection_reasons, now_ist)
            return decision, None

        sizing = decision.sizing
        pos_id = f"{candidate.symbol}:{candidate.strategy_id}:{int(now_ist.timestamp())}:{len(self.positions.all_positions())+1}"
        if not self.ledger.reserve(
            pos_id, sizing.capital_required_inr, sizing.estimated_charges_inr, now_ist
        ):
            decision.eligible = False
            decision.signal_tier = "REJECTED"
            decision.rejection_reasons.append("Capital reservation failed (race/duplicate).")
            self._record_rejection(candidate, decision.rejection_reasons, now_ist)
            return decision, None

        pos = ManagedPosition(
            position_id=pos_id,
            session_date=self.config.session_date,
            instrument_key=candidate.instrument_key,
            symbol=candidate.symbol,
            strategy_id=candidate.strategy_id,
            sector=str(candidate.market_context.get("sector", "UNKNOWN")),
            state=PositionState.AWAITING_CONFIRMATION,
            signal_tier=decision.signal_tier,
            proposed_entry_price=sizing.effective_entry_price,
            proposed_qty=sizing.qty,
            proposed_stop_loss=candidate.stop_loss,
            proposed_target=candidate.target,
            reserved_capital_inr=sizing.capital_required_inr,
            planned_risk_inr=sizing.planned_risk_inr,
            reservation_expires_at_ist=candidate.expires_at_ist,
            max_hold_until_ist=now_ist + timedelta(minutes=self.max_hold_minutes),
        )
        self.positions.persist(pos, now_ist)
        return decision, pos

    def monitor_positions(
        self,
        latest_prices: dict[str, float],
        now_ist: datetime,
        *,
        invalidated_keys: set[str] | None = None,
    ) -> list[ExitAlertEvent]:
        """Continuously monitor reservations, trailing stops, and exit triggers (AI-free)."""
        alerts: list[ExitAlertEvent] = []
        invalidated = invalidated_keys or set()

        # 1. Expire timed-out capital reservations
        for p in list(self.positions.all_positions()):
            if (
                p.state in (PositionState.CAPITAL_RESERVED, PositionState.AWAITING_CONFIRMATION)
                and now_ist >= p.reservation_expires_at_ist
            ):
                self.positions.cancel_or_reject_entry(p.position_id, "Reservation expired", now_ist)

        # 2. Monitor active positions & compute unrealized P&L
        total_unrealized = 0.0
        daily_loss_breached = (
            self.ledger.realized_pnl_inr <= -self.config.effective_max_daily_loss_inr()
        )

        for p in list(self.positions.active_positions()):
            px = latest_prices.get(p.instrument_key)
            if px is None or p.confirmed_entry_price is None:
                continue

            unrealized = (px - p.confirmed_entry_price) * p.confirmed_qty
            total_unrealized += unrealized

            # Trailing stop-loss update
            gain_pct = (px - p.confirmed_entry_price) / p.confirmed_entry_price * 100.0
            if gain_pct >= self.trailing_sl_activate_pct:
                new_trail = round(px * (1.0 - self.trailing_sl_distance_pct / 100.0), 2)
                if p.trailing_stop_loss is None or new_trail > p.trailing_stop_loss:
                    p.trailing_stop_loss = new_trail
                    self.positions.persist(p, now_ist)

            active_sl = max(p.proposed_stop_loss, p.trailing_stop_loss or 0.0)
            reason: str | None = None
            note = ""

            if px <= active_sl:
                reason = "STOP_LOSS_OR_TRAILING_SL"
                note = f"Price {px:.2f} <= active SL {active_sl:.2f} (gap slippage possible)."
            elif px >= p.proposed_target:
                reason = "TARGET_ACHIEVED"
                note = f"Price {px:.2f} >= target {p.proposed_target:.2f}."
            elif p.instrument_key in invalidated:
                reason = "STRATEGY_INVALIDATED"
            elif daily_loss_breached:
                reason = "DAILY_RISK_LIMIT_BREACHED"
            elif now_ist.time() >= self.config.trading_end_ist:
                reason = "EOD_CLOSURE_REMINDER"
            elif p.max_hold_until_ist and now_ist >= p.max_hold_until_ist:
                reason = "MAX_HOLD_DURATION"

            if reason is not None and p.state == PositionState.ACTIVE:
                p.state = PositionState.EXIT_DETECTED
                p.exit_reason = reason
                self.positions.persist(p, now_ist)
                alerts.append(
                    ExitAlertEvent(
                        position_id=p.position_id,
                        symbol=p.symbol,
                        instrument_key=p.instrument_key,
                        trigger_reason=reason,
                        trigger_price=px,
                        ts_ist=now_ist,
                        note=note,
                    )
                )

        self.ledger.update_unrealized_pnl(total_unrealized)
        return alerts

    def _record_rejection(
        self, candidate: OpportunityCandidate, reasons: list[str], now_ist: datetime
    ) -> None:
        rec = {
            "session_date": self.config.session_date.isoformat(),
            "ts_ist": now_ist.isoformat(),
            "instrument_key": candidate.instrument_key,
            "symbol": candidate.symbol,
            "strategy_id": candidate.strategy_id,
            "technical_score": candidate.ranking_score,
            "reasons": reasons,
        }
        self.rejections.append(rec)
        self.store._conn.execute(
            """
            INSERT INTO risk_rejections (session_date, ts_ist, instrument_key, symbol, strategy_id, reasons_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                self.config.session_date.isoformat(),
                now_ist.isoformat(),
                candidate.instrument_key,
                candidate.symbol,
                candidate.strategy_id,
                json.dumps(reasons),
            ),
        )
        self.store._conn.commit()

    def export_reports(self, output_dir: Path) -> tuple[Path, Path]:
        """Export machine-readable risk rejection report and daily capital/position ledger."""
        output_dir.mkdir(parents=True, exist_ok=True)
        rej_path = output_dir / "risk_rejections.json"
        ledger_path = output_dir / "daily_capital_ledger.json"

        rej_path.write_text(json.dumps(self.rejections, indent=2), encoding="utf-8")
        ledger_payload = {
            "ledger": self.ledger.snapshot().model_dump(mode="json"),
            "invariant_valid": self.ledger.verify_invariant(),
            "positions": [p.model_dump(mode="json") for p in self.positions.all_positions()],
        }
        ledger_path.write_text(json.dumps(ledger_payload, indent=2), encoding="utf-8")
        return rej_path, ledger_path
