"""Structured Telegram message formatters and inline keyboards (research/paper only)."""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from nse_assistant.ai.schemas import HydrogenAssessment
from nse_assistant.analysis.ranker import OpportunityCandidate
from nse_assistant.backtest.costs import NSECostModel
from nse_assistant.risk.engine import ExitAlertEvent
from nse_assistant.risk.ledger import LedgerSnapshot
from nse_assistant.risk.position_manager import ManagedPosition
from nse_assistant.risk.sizing import SizingResult


def format_entry_notification(
    candidate: OpportunityCandidate,
    position: ManagedPosition,
    sizing: SizingResult,
    ai_assessment: HydrogenAssessment | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Format a research entry notification with all 16 required fields."""
    ai_line = (
        f"{ai_assessment.assessment} — {ai_assessment.explanation[:160]}"
        if ai_assessment is not None
        else "Deterministic-only (AI unavailable or skipped)"
    )
    text = (
        f"[RESEARCH / PAPER TRADING ONLY — NO REAL-MONEY ORDERS]\n"
        f"Symbol: {candidate.symbol} ({candidate.instrument_key})\n"
        f"Strategy: {candidate.strategy_id} ({position.signal_tier})\n"
        f"Market Time: {candidate.detected_at_ist.strftime('%Y-%m-%d %H:%M:%S IST')}\n"
        f"Entry Range: ₹{candidate.entry_range[0]:.2f} – ₹{candidate.entry_range[1]:.2f}\n"
        f"Suggested Qty: {sizing.qty} shares\n"
        f"Required Capital: ₹{sizing.capital_required_inr:,.2f}\n"
        f"Stop-Loss: ₹{candidate.stop_loss:.2f} | Target: ₹{candidate.target:.2f}\n"
        f"Est. Charges: ₹{sizing.estimated_charges_inr:.2f}\n"
        f"Potential Net Profit: ₹{sizing.net_reward_inr:,.2f}\n"
        f"Planned Loss (incl. costs): ₹{sizing.planned_risk_inr:,.2f}\n"
        f"Net R:R Ratio: {sizing.net_rr_ratio:.2f}\n"
        f"Technical Reasoning: {candidate.explanation}\n"
        f"AI Assessment: {ai_line}\n"
        f"Expires At: {candidate.expires_at_ist.strftime('%H:%M:%S IST')}"
    )
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Confirm Simulated Entry",
                    callback_data=f"confirm_entry:{position.position_id}",
                ),
                InlineKeyboardButton(
                    "Skip Opportunity",
                    callback_data=f"skip_entry:{position.position_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    "View Detailed Analysis",
                    callback_data=f"details:{position.position_id}",
                )
            ],
        ]
    )
    return text, keyboard


def format_exit_notification(
    position: ManagedPosition,
    exit_event: ExitAlertEvent,
    cost_model: NSECostModel | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Format high-priority exit notification (independent of Hydrogen AI)."""
    cm = cost_model or NSECostModel()
    entry_px = position.confirmed_entry_price or position.proposed_entry_price
    qty = position.confirmed_qty or position.proposed_qty
    bd = cm.calculate_round_trip(
        trade_date=exit_event.ts_ist.date(),
        qty=qty,
        entry_price=entry_px,
        exit_price=exit_event.trigger_price,
    )
    text = (
        f"[URGENT EXIT ALERT — RESEARCH / PAPER TRADING]\n"
        f"Symbol: {position.symbol} | Reason: {exit_event.trigger_reason}\n"
        f"Time: {exit_event.ts_ist.strftime('%H:%M:%S IST')}\n"
        f"Confirmed Entry: ₹{entry_px:.2f} × {qty} shares\n"
        f"Current Price: ₹{exit_event.trigger_price:.2f}\n"
        f"Est. Gross P&L: ₹{bd.gross_pnl:,.2f} | Est. Net P&L: ₹{bd.net_pnl:,.2f}\n"
        f"Note: Notification does NOT execute a broker exit. Confirm simulated exit below."
    )
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Confirm Simulated Exit",
                    callback_data=f"confirm_exit:{position.position_id}:{exit_event.trigger_price:.2f}",
                )
            ]
        ]
    )
    return text, keyboard


def format_health_notification(event_type: str, details: str, ts_str: str) -> str:
    return f"[SYSTEM HEALTH: {event_type}] ({ts_str})\n{details}"


def format_daily_report(
    ledger: LedgerSnapshot,
    positions: list[ManagedPosition],
    ai_requests_used: int,
) -> str:
    closed = [p for p in positions if p.state.value == "CLOSED"]
    wins = sum(1 for p in closed if p.realized_net_pnl_inr > 0)
    return (
        f"[DAILY RESEARCH SUMMARY — {ledger.session_date.isoformat()}]\n"
        f"Opening Capital: ₹{ledger.opening_capital_inr:,.2f}\n"
        f"Closing Capital: ₹{ledger.closing_capital_inr:,.2f}\n"
        f"Realized Net P&L: ₹{ledger.realized_pnl_inr:,.2f}\n"
        f"Unrealized P&L: ₹{ledger.unrealized_pnl_inr:,.2f}\n"
        f"Charges: ₹{ledger.realized_charges_inr:,.2f}\n"
        f"Closed Trades: {len(closed)} (Wins: {wins})\n"
        f"AI Requests Used: {ai_requests_used}"
    )
