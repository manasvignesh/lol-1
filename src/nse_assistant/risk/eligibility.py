"""Personalised opportunity eligibility & allocation layer (separate from technical score)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.backtest.validation import QualificationStatus
from nse_assistant.risk.daily_config import DailyTradingConfig
from nse_assistant.risk.sizing import PositionSizer, SizingResult


class EligibilityCriteria(BaseModel):
    min_net_rr: float = 1.1
    min_liquidity_volume: int = 100
    max_atr_pct: float = 3.0


class EligibilityDecision(BaseModel):
    """Explicit risk & allocation decision kept separate from technical ranking_score."""

    eligible: bool
    signal_tier: Literal["RESEARCH_SIMULATION", "QUALIFIED_TRADING", "REJECTED"]
    technical_score: float
    sizing: SizingResult | None = None
    rejection_reasons: list[str] = Field(default_factory=list)


class EligibilityAndAllocationEngine:
    """Evaluates whether a technical candidate satisfies capital, risk, and qualification rules."""

    def __init__(
        self,
        sizer: PositionSizer | None = None,
        criteria: EligibilityCriteria | None = None,
    ) -> None:
        self.sizer = sizer or PositionSizer()
        self.criteria = criteria or EligibilityCriteria()

    def evaluate(
        self,
        candidate: OpportunityCandidate,
        *,
        config: DailyTradingConfig,
        strategy_status: QualificationStatus,
        available_capital_inr: float,
        open_positions_count: int,
        open_instrument_keys: set[str],
        open_sector_counts: dict[str, int],
        total_open_planned_risk_inr: float,
        daily_trades_taken: int,
        consecutive_losses: int,
        realized_daily_pnl_inr: float,
        emergency_halted: bool,
        now_ist: datetime,
    ) -> EligibilityDecision:
        reasons: list[str] = []

        # 1. Strategy qualification enforcement
        if config.mode == "real_money_alert" and strategy_status != QualificationStatus.PASSED:
            reasons.append(
                f"Strategy '{candidate.strategy_id}' is {strategy_status.value}; "
                "blocked from real-money alerts."
            )

        # 2. Emergency halt & freshness
        if emergency_halted:
            reasons.append("Emergency signal suspension active.")
        if candidate.data_freshness == DataFreshness.STALE:
            reasons.append("Stale market data cannot trigger entries.")
        if now_ist >= candidate.expires_at_ist:
            reasons.append("Candidate signal already expired.")

        # 3. Daily loss, overtrading & consecutive-loss lockouts
        max_loss = config.effective_max_daily_loss_inr()
        if realized_daily_pnl_inr <= -max_loss:
            reasons.append(f"Daily loss limit reached (PnL={realized_daily_pnl_inr:.2f} <= -{max_loss:.2f}).")
        if daily_trades_taken >= config.max_daily_trades:
            reasons.append(f"Max daily trades reached ({daily_trades_taken}/{config.max_daily_trades}).")
        if consecutive_losses >= config.max_consecutive_losses:
            reasons.append(f"Consecutive loss lockout ({consecutive_losses}/{config.max_consecutive_losses}).")

        # 4. Portfolio exposure, duplicate & sector correlation limits
        if open_positions_count >= config.max_simultaneous_positions:
            reasons.append(f"Max simultaneous positions reached ({open_positions_count}).")
        if candidate.instrument_key in open_instrument_keys:
            reasons.append(f"Duplicate position/reservation already open for {candidate.symbol}.")
        sector = str(candidate.market_context.get("sector", "UNKNOWN"))
        if open_sector_counts.get(sector, 0) >= config.max_sector_positions:
            reasons.append(f"Sector exposure limit reached for {sector}.")

        max_port_risk = config.daily_capital_inr * (config.max_portfolio_risk_pct / 100.0)
        risk_budget = min(
            config.risk_budget_per_trade_inr(),
            max(0.0, max_port_risk - total_open_planned_risk_inr),
        )
        if risk_budget <= 0:
            reasons.append("Maximum aggregate portfolio risk allowance exhausted.")

        # 5. Deterministic whole-share position sizing after estimated costs
        mid_entry = round((candidate.entry_range[0] + candidate.entry_range[1]) / 2.0, 2)
        sizing = self.sizer.calculate_size(
            trade_date=now_ist.date(),
            available_capital_inr=available_capital_inr,
            risk_budget_inr=risk_budget,
            entry_price=mid_entry,
            stop_loss=candidate.stop_loss,
            target=candidate.target,
        )
        if not sizing.approved:
            reasons.append(sizing.rejection_reason or "Position sizing rejected.")
        elif sizing.net_rr_ratio < self.criteria.min_net_rr:
            reasons.append(
                f"Net R:R after costs ({sizing.net_rr_ratio:.2f}) < {self.criteria.min_net_rr:.2f}."
            )

        if reasons:
            return EligibilityDecision(
                eligible=False,
                signal_tier="REJECTED",
                technical_score=candidate.ranking_score,
                sizing=sizing,
                rejection_reasons=reasons,
            )

        tier = (
            "RESEARCH_SIMULATION"
            if strategy_status != QualificationStatus.PASSED
            else "QUALIFIED_TRADING"
        )
        return EligibilityDecision(
            eligible=True,
            signal_tier=tier,
            technical_score=candidate.ranking_score,
            sizing=sizing,
        )
