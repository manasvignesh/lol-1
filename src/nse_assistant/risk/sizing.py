"""Deterministic, cost-aware position sizing engine (cash equity, zero leverage)."""

from datetime import date

from pydantic import BaseModel

from nse_assistant.backtest.costs import NSECostModel


class SizingResult(BaseModel):
    """Output of deterministic position sizing."""

    approved: bool
    qty: int = 0
    effective_entry_price: float = 0.0
    capital_required_inr: float = 0.0
    planned_risk_inr: float = 0.0
    estimated_charges_inr: float = 0.0
    net_reward_inr: float = 0.0
    net_rr_ratio: float = 0.0
    rejection_reason: str | None = None


class PositionSizer:
    """Computes whole-share quantity bounded by both affordability and net risk after costs."""

    def __init__(
        self,
        cost_model: NSECostModel | None = None,
        slippage_pct: float = 0.05,
        half_spread_pct: float = 0.025,
    ) -> None:
        self.cost_model = cost_model or NSECostModel()
        self.slippage_pct = slippage_pct
        self.half_spread_pct = half_spread_pct

    def calculate_size(
        self,
        *,
        trade_date: date,
        available_capital_inr: float,
        risk_budget_inr: float,
        entry_price: float,
        stop_loss: float,
        target: float,
    ) -> SizingResult:
        """Return max whole-share qty satisfying affordability and planned risk after charges."""
        if entry_price <= 0 or stop_loss <= 0 or entry_price <= stop_loss:
            return SizingResult(
                approved=False,
                rejection_reason="Invalid entry/stop-loss geometry for long cash equity.",
            )
        if available_capital_inr < entry_price or risk_budget_inr <= 0:
            return SizingResult(
                approved=False,
                rejection_reason="Insufficient unallocated capital or zero risk budget.",
            )

        friction_mult = 1.0 + (self.slippage_pct + self.half_spread_pct) / 100.0
        eff_entry = round(entry_price * friction_mult, 2)
        risk_per_share = max(eff_entry - stop_loss, 0.05)

        max_qty_cash = int(available_capital_inr // eff_entry)
        max_qty_risk = int(risk_budget_inr // risk_per_share)
        qty = min(max_qty_cash, max_qty_risk)

        if qty <= 0:
            return SizingResult(
                approved=False,
                effective_entry_price=eff_entry,
                rejection_reason=(
                    f"Zero affordable/risk-valid whole shares "
                    f"(capital={available_capital_inr:.2f}, risk_budget={risk_budget_inr:.2f}, "
                    f"eff_entry={eff_entry:.2f}, risk/sh={risk_per_share:.2f})."
                ),
            )

        # Refine downward so planned loss + estimated round-trip charges <= risk_budget_inr
        # and capital required + entry charges <= available_capital_inr
        while qty > 0:
            sl_costs = self.cost_model.calculate_round_trip(
                trade_date=trade_date,
                qty=qty,
                entry_price=eff_entry,
                exit_price=stop_loss,
            )
            planned_loss_with_costs = (eff_entry - stop_loss) * qty + sl_costs.total_statutory_and_brokerage
            capital_needed = qty * eff_entry + sl_costs.buy_brokerage + sl_costs.stamp_duty
            if planned_loss_with_costs <= risk_budget_inr and capital_needed <= available_capital_inr:
                tgt_costs = self.cost_model.calculate_round_trip(
                    trade_date=trade_date,
                    qty=qty,
                    entry_price=eff_entry,
                    exit_price=target,
                )
                net_reward = tgt_costs.net_pnl
                net_rr = round(net_reward / planned_loss_with_costs, 2) if planned_loss_with_costs > 0 else 0.0
                return SizingResult(
                    approved=True,
                    qty=qty,
                    effective_entry_price=eff_entry,
                    capital_required_inr=round(qty * eff_entry, 2),
                    planned_risk_inr=round(planned_loss_with_costs, 2),
                    estimated_charges_inr=tgt_costs.total_statutory_and_brokerage,
                    net_reward_inr=round(net_reward, 2),
                    net_rr_ratio=net_rr,
                )
            qty -= 1

        return SizingResult(
            approved=False,
            effective_entry_price=eff_entry,
            rejection_reason="After transaction charges, no whole-share quantity fits risk/capital limits.",
        )
