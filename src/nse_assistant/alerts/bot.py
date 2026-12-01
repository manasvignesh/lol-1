"""Interactive Telegram bot with strict allowlist auth, 12 commands, and idempotent callbacks."""

import sqlite3
from datetime import datetime
from typing import Callable

from telegram import Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from nse_assistant.ai.antigravity_provider import AntigravityCLIProvider
from nse_assistant.alerts.formatter import format_daily_report
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.models import IST, SystemHealth
from nse_assistant.risk.engine import RiskAndExitEngine
from nse_assistant.risk.position_manager import PositionState
from nse_assistant.storage.sqlite_store import SQLiteStore


class TradingTelegramBot:
    """Authorized-only Telegram interface for research/paper trade management."""

    def __init__(
        self,
        *,
        store: SQLiteStore,
        risk_engine: RiskAndExitEngine,
        allowed_user_ids: set[int],
        allowed_chat_ids: set[int],
        health_fn: Callable[[], SystemHealth],
        latest_prices_fn: Callable[[], dict[str, float]],
        freshness_fn: Callable[[], DataFreshness],
        valid_signals_fn: Callable[[], list[OpportunityCandidate]],
        ai_provider: AntigravityCLIProvider | None = None,
    ) -> None:
        self.store = store
        self.risk_engine = risk_engine
        self.allowed_user_ids = allowed_user_ids
        self.allowed_chat_ids = allowed_chat_ids
        self.health_fn = health_fn
        self.latest_prices_fn = latest_prices_fn
        self.freshness_fn = freshness_fn
        self.valid_signals_fn = valid_signals_fn
        self.ai_provider = ai_provider
        self.unauthorized_attempts = 0

    def is_authorized(self, user_id: int | None, chat_id: int | None) -> bool:
        """Strictly enforce user & chat allowlist."""
        if user_id is None or chat_id is None:
            return False
        if not self.allowed_user_ids or not self.allowed_chat_ids:
            return False
        return user_id in self.allowed_user_ids and chat_id in self.allowed_chat_ids

    def handle_command(
        self,
        *,
        command: str,
        args: list[str],
        user_id: int | None,
        chat_id: int | None,
        now_ist: datetime | None = None,
    ) -> str:
        """Pure command handler testable both directly and via python-telegram-bot."""
        if not self.is_authorized(user_id, chat_id):
            self.unauthorized_attempts += 1
            return "Unauthorized access rejected."

        now = now_ist or datetime.now(IST)
        cmd = command.lstrip("/").lower().split("@")[0]

        if cmd == "start":
            return (
                "NSE AI Trading Assistant (Research / Paper Mode) initialized.\n"
                "Use /help to view available commands."
            )

        if cmd == "help":
            return (
                "Available commands:\n"
                "/start - Initialize session\n"
                "/status - Engine, market data & AI health\n"
                "/budget [amount confirm] - View or update daily capital\n"
                "/risk [pct confirm] - View or update risk % per trade\n"
                "/positions - Active positions & unrealized P&L\n"
                "/signals - Current valid research opportunities\n"
                "/pnl - Realized & unrealized daily P&L\n"
                "/ai - AI model, health & quota usage\n"
                "/pause - Suspend new entry signals (exits stay active)\n"
                "/resume - Resume entry signals after checks\n"
                "/report - Daily trading summary\n"
                "/help - Show this help"
            )

        if cmd == "status":
            h = self.health_fn()
            ai_state = (
                f"{self.ai_provider.name} (used={self.ai_provider.requests_used}/"
                f"{self.ai_provider.config.max_requests_per_session})"
                if self.ai_provider
                else "Not configured"
            )
            return (
                f"Mode: {h.mode} | Feed: {h.feed_status.value} | Session: {h.session_state.value}\n"
                f"Monitored: {h.monitored_count} (Active={h.active_instruments}, Stale={h.stale_instruments})\n"
                f"Halted: {self.risk_engine.emergency_halted} | AI: {ai_state}"
            )

        if cmd == "budget":
            if not args:
                snap = self.risk_engine.ledger.snapshot()
                return (
                    f"Daily Capital: ₹{snap.opening_capital_inr:,.2f} | "
                    f"Available: ₹{snap.available_capital_inr:,.2f} | "
                    f"Reserved: ₹{snap.reserved_capital_inr:,.2f}\n"
                    f"To update: /budget <amount> confirm"
                )
            if len(args) < 2 or args[1].lower() != "confirm":
                return "Confirmation required: send `/budget <amount> confirm`."
            try:
                new_cap = float(args[0])
                if new_cap <= 0 or new_cap > 100_000_000:
                    return "Invalid capital amount."
            except ValueError:
                return "Invalid numeric amount."
            if self.risk_engine.positions.open_or_reserved_positions():
                return "Cannot change opening daily capital while positions or reservations are open."
            self.risk_engine.config = self.risk_engine.config.model_copy(
                update={"daily_capital_inr": new_cap}
            )
            self.risk_engine.config_manager.save(self.risk_engine.config)
            self.risk_engine.ledger.opening_capital_inr = round(new_cap, 2)
            self.risk_engine.ledger.available_capital_inr = round(
                new_cap + self.risk_engine.ledger.realized_pnl_inr, 2
            )
            return f"Daily capital updated to ₹{new_cap:,.2f}."

        if cmd == "risk":
            if not args:
                cfg = self.risk_engine.config
                return (
                    f"Risk/Trade: {cfg.risk_per_trade_pct}% (₹{cfg.risk_budget_per_trade_inr():,.2f}) | "
                    f"Max Daily Loss: ₹{cfg.effective_max_daily_loss_inr():,.2f}\n"
                    f"To update: /risk <pct> confirm"
                )
            if len(args) < 2 or args[1].lower() != "confirm":
                return "Confirmation required: send `/risk <pct> confirm`."
            try:
                pct = float(args[0])
                if pct <= 0 or pct > 5.0:
                    return "Risk % must be between 0 and 5.0."
            except ValueError:
                return "Invalid numeric risk percentage."
            self.risk_engine.config = self.risk_engine.config_manager.update_mid_session(
                self.risk_engine.config.session_date, risk_per_trade_pct=pct
            )
            return f"Forward risk per trade updated to {pct:.2f}%."

        if cmd == "positions":
            active = self.risk_engine.positions.active_positions()
            if not active:
                return "No active positions."
            prices = self.latest_prices_fn()
            lines = []
            for p in active:
                px = prices.get(p.instrument_key, p.confirmed_entry_price or 0.0)
                unr = (px - (p.confirmed_entry_price or px)) * p.confirmed_qty
                lines.append(
                    f"{p.symbol}: {p.confirmed_qty} @ ₹{p.confirmed_entry_price:.2f} | "
                    f"CMP ₹{px:.2f} | Unr P&L ₹{unr:,.2f}"
                )
            return "\n".join(lines)

        if cmd == "signals":
            sigs = self.valid_signals_fn()
            if not sigs:
                return "No active research opportunities."
            return "\n".join(
                f"{s.symbol} ({s.strategy_id}) | Entry ₹{s.entry_range[0]:.2f}-{s.entry_range[1]:.2f} | Score {s.ranking_score}"
                for s in sigs[:10]
            )

        if cmd == "pnl":
            snap = self.risk_engine.ledger.snapshot()
            return (
                f"Realized Net P&L: ₹{snap.realized_pnl_inr:,.2f}\n"
                f"Unrealized P&L: ₹{snap.unrealized_pnl_inr:,.2f}\n"
                f"Charges: ₹{snap.realized_charges_inr:,.2f}\n"
                f"Remaining Daily Risk Allowance: ₹{snap.remaining_daily_risk_allowance_inr:,.2f}"
            )

        if cmd == "ai":
            if not self.ai_provider:
                return "AI provider not configured."
            p = self.ai_provider
            return (
                f"Model: {p.name}\n"
                f"CLI Installed: {p.is_cli_installed()} | Circuit Open: {p.is_circuit_open()}\n"
                f"Requests Used: {p.requests_used}/{p.config.max_requests_per_session}\n"
                f"Tokens Used: {p.total_tokens_used:,}\n"
                f"Last Issue: {p.last_unavailable_reason or 'None'}"
            )

        if cmd == "pause":
            self.risk_engine.suspend_signals("Paused via Telegram /pause", now)
            return "Entry signals paused. Deterministic exit monitoring remains active."

        if cmd == "resume":
            if (
                self.risk_engine.ledger.realized_pnl_inr
                <= -self.risk_engine.config.effective_max_daily_loss_inr()
            ):
                return "Cannot resume: daily loss limit already reached."
            self.risk_engine.emergency_halted = False
            self.store.log_health_event(now, "SIGNALS_RESUMED", "Resumed via Telegram /resume")
            return "Entry signals resumed after eligibility checks."

        if cmd == "report":
            snap = self.risk_engine.ledger.snapshot()
            used = self.ai_provider.requests_used if self.ai_provider else 0
            return format_daily_report(snap, self.risk_engine.positions.all_positions(), used)

        return "Unknown command. Use /help."

    def handle_callback(
        self,
        *,
        callback_id: str,
        user_id: int | None,
        chat_id: int | None,
        data: str,
        now_ist: datetime | None = None,
    ) -> str:
        """Idempotent callback handler with live price, expiry, and risk revalidation."""
        if not self.is_authorized(user_id, chat_id):
            self.unauthorized_attempts += 1
            return "Unauthorized callback rejected."

        now = now_ist or datetime.now(IST)
        try:
            self.store._conn.execute(
                "INSERT INTO processed_callbacks (callback_id, ts_ist) VALUES (?, ?)",
                (callback_id, now.isoformat()),
            )
            self.store._conn.commit()
        except sqlite3.IntegrityError:
            return "Duplicate callback ignored."

        action, _, rest = data.partition(":")

        if action == "confirm_entry" and rest:
            pos_id = rest
            pos = self.risk_engine.positions._positions.get(pos_id)
            if pos is None:
                return "Position not found."
            if pos.state not in (PositionState.CAPITAL_RESERVED, PositionState.AWAITING_CONFIRMATION):
                return f"Cannot confirm entry: position is {pos.state.value}."
            if now >= pos.reservation_expires_at_ist:
                self.risk_engine.positions.cancel_or_reject_entry(pos_id, "Expired on confirm", now)
                return "Signal expired. Entry rejected and reservation released."
            if self.freshness_fn() == DataFreshness.STALE:
                return "Market data is STALE. Entry rejected."
            if self.risk_engine.emergency_halted:
                return "System is paused/halted. Entry rejected."

            px = self.latest_prices_fn().get(pos.instrument_key, pos.proposed_entry_price)
            if px <= pos.proposed_stop_loss:
                return f"Current price ₹{px:.2f} <= stop-loss ₹{pos.proposed_stop_loss:.2f}. Rejected."

            confirmed = self.risk_engine.positions.confirm_entry(
                pos_id, actual_entry_price=px, actual_qty=pos.proposed_qty, now_ist=now
            )
            return (
                f"Simulated entry confirmed: {confirmed.symbol} "
                f"{confirmed.confirmed_qty} @ ₹{confirmed.confirmed_entry_price:.2f}."
            )

        if action == "skip_entry" and rest:
            pos_id = rest
            if pos_id not in self.risk_engine.positions._positions:
                return "Position not found."
            self.risk_engine.positions.cancel_or_reject_entry(pos_id, "Skipped by user", now)
            return "Opportunity skipped and capital reservation released."

        if action == "details" and rest:
            pos_id = rest
            pos = self.risk_engine.positions._positions.get(pos_id)
            if pos is None:
                return "Position not found."
            return (
                f"{pos.symbol} ({pos.strategy_id}) | State: {pos.state.value}\n"
                f"Proposed: {pos.proposed_qty} @ ₹{pos.proposed_entry_price:.2f} | "
                f"SL ₹{pos.proposed_stop_loss:.2f} | Target ₹{pos.proposed_target:.2f}"
            )

        if action == "confirm_exit" and ":" in rest:
            pos_id, price_str = rest.rsplit(":", 1)
            try:
                exit_px = float(price_str)
            except ValueError:
                return "Invalid exit price."
            pos = self.risk_engine.positions._positions.get(pos_id)
            if pos is None:
                return "Position not found."
            closed = self.risk_engine.positions.confirm_exit(
                pos_id,
                actual_exit_price=exit_px,
                exit_reason=pos.exit_reason or "MANUAL_TELEGRAM_EXIT",
                now_ist=now,
            )
            return (
                f"Simulated exit confirmed: {closed.symbol} @ ₹{closed.confirmed_exit_price:.2f} | "
                f"Net P&L: ₹{closed.realized_net_pnl_inr:,.2f}"
            )

        return "Unknown callback action."

    def build_application(self, bot_token: str) -> Application:
        """Build python-telegram-bot Application wired to commands and callbacks."""
        app = Application.builder().token(bot_token).build()

        async def _cmd_wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            if not update.effective_message or not update.effective_user or not update.effective_chat:
                return
            txt = update.effective_message.text or ""
            parts = txt.strip().split()
            cmd = parts[0] if parts else ""
            reply = self.handle_command(
                command=cmd,
                args=parts[1:],
                user_id=update.effective_user.id,
                chat_id=update.effective_chat.id,
            )
            await update.effective_message.reply_text(reply)

        async def _cb_wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            q = update.callback_query
            if not q or not update.effective_user or not update.effective_chat:
                return
            await q.answer()
            reply = self.handle_callback(
                callback_id=q.id,
                user_id=update.effective_user.id,
                chat_id=update.effective_chat.id,
                data=q.data or "",
            )
            await q.edit_message_text(reply)

        for name in (
            "start", "status", "budget", "risk", "positions", "signals",
            "pnl", "ai", "pause", "resume", "report", "help",
        ):
            app.add_handler(CommandHandler(name, _cmd_wrapper))
        app.add_handler(CallbackQueryHandler(_cb_wrapper))
        return app
