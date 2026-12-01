"""Daily trading configuration model, persistence, and terminal morning workflow."""

from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, Field
from rich.console import Console
from rich.prompt import Confirm, FloatPrompt, IntPrompt, Prompt

from nse_assistant.models import IST
from nse_assistant.storage.sqlite_store import SQLiteStore


class DailyTradingConfig(BaseModel):
    """User-defined daily capital, risk, and session preferences."""

    session_date: date = Field(default_factory=lambda: datetime.now(IST).date())
    daily_capital_inr: float = Field(default=100_000.0, gt=0)
    risk_per_trade_pct: float = Field(default=1.0, gt=0, le=5.0)
    max_daily_loss_inr: float | None = Field(default=None, gt=0)
    max_daily_loss_pct: float = Field(default=3.0, gt=0, le=20.0)
    max_simultaneous_positions: int = Field(default=3, ge=1, le=20)
    max_daily_trades: int = Field(default=6, ge=1, le=50)
    max_consecutive_losses: int = Field(default=3, ge=1, le=10)
    max_sector_positions: int = Field(default=2, ge=1, le=10)
    max_portfolio_risk_pct: float = Field(default=3.0, gt=0, le=20.0)
    trading_start_ist: time = time(9, 15)
    trading_end_ist: time = time(15, 20)
    mode: Literal["research_paper", "real_money_alert"] = "research_paper"

    def effective_max_daily_loss_inr(self) -> float:
        """Resolve daily loss cap in INR (uses explicit INR if set, else % of capital)."""
        pct_cap = self.daily_capital_inr * (self.max_daily_loss_pct / 100.0)
        if self.max_daily_loss_inr is not None:
            return round(min(self.max_daily_loss_inr, pct_cap), 2)
        return round(pct_cap, 2)

    def risk_budget_per_trade_inr(self) -> float:
        """Planned maximum risk per trade in INR."""
        return round(self.daily_capital_inr * (self.risk_per_trade_pct / 100.0), 2)


class DailyConfigManager:
    """Persists daily trading configuration and supports safe mid-session updates."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def save(self, cfg: DailyTradingConfig) -> None:
        """Persist configuration for `cfg.session_date`."""
        self.store._conn.execute(
            """
            INSERT INTO daily_configs (session_date, config_json, updated_at_ist)
            VALUES (?, ?, ?)
            ON CONFLICT(session_date) DO UPDATE SET
                config_json=excluded.config_json,
                updated_at_ist=excluded.updated_at_ist
            """,
            (
                cfg.session_date.isoformat(),
                cfg.model_dump_json(),
                datetime.now(IST).isoformat(),
            ),
        )
        self.store._conn.commit()

    def load(self, session_date: date | None = None) -> DailyTradingConfig | None:
        """Load persisted configuration for `session_date`."""
        day = (session_date or datetime.now(IST).date()).isoformat()
        row = self.store._conn.execute(
            "SELECT config_json FROM daily_configs WHERE session_date = ?", (day,)
        ).fetchone()
        if not row:
            return None
        return DailyTradingConfig.model_validate_json(row["config_json"])

    def update_mid_session(
        self,
        session_date: date,
        *,
        risk_per_trade_pct: float | None = None,
        max_simultaneous_positions: int | None = None,
        max_daily_trades: int | None = None,
        max_consecutive_losses: int | None = None,
    ) -> DailyTradingConfig:
        """Safely update forward-looking limits without altering past trade history."""
        current = self.load(session_date) or DailyTradingConfig(session_date=session_date)
        updates: dict[str, object] = {}
        if risk_per_trade_pct is not None:
            updates["risk_per_trade_pct"] = risk_per_trade_pct
        if max_simultaneous_positions is not None:
            updates["max_simultaneous_positions"] = max_simultaneous_positions
        if max_daily_trades is not None:
            updates["max_daily_trades"] = max_daily_trades
        if max_consecutive_losses is not None:
            updates["max_consecutive_losses"] = max_consecutive_losses
        updated = current.model_copy(update=updates)
        self.save(updated)
        return updated

    def interactive_morning_prompt(self, console: Console | None = None) -> DailyTradingConfig:
        """Terminal-based morning configuration workflow."""
        c = console or Console()
        c.print("[bold]Morning Daily Trading Configuration (INR, No Leverage)[/bold]")
        capital = FloatPrompt.ask("Available daily capital (INR)", default=100000.0, console=c)
        risk_pct = FloatPrompt.ask("Max risk per trade (%)", default=1.0, console=c)
        max_loss_pct = FloatPrompt.ask("Max daily loss (%)", default=3.0, console=c)
        max_pos = IntPrompt.ask("Max simultaneous positions", default=3, console=c)
        max_trades = IntPrompt.ask("Max daily trades", default=6, console=c)
        max_consec = IntPrompt.ask("Max consecutive losses", default=3, console=c)
        paper = Confirm.ask("Use research/paper trading mode?", default=True, console=c)
        mode = "research_paper" if paper else Prompt.ask(
            "Mode", choices=["research_paper", "real_money_alert"], default="research_paper", console=c
        )
        cfg = DailyTradingConfig(
            daily_capital_inr=capital,
            risk_per_trade_pct=risk_pct,
            max_daily_loss_pct=max_loss_pct,
            max_simultaneous_positions=max_pos,
            max_daily_trades=max_trades,
            max_consecutive_losses=max_consec,
            mode=mode,  # type: ignore[arg-type]
        )
        self.save(cfg)
        return cfg
