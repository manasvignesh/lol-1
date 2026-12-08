"""Date-aware, configurable Indian NSE equity intraday transaction cost model."""

from datetime import date

from pydantic import BaseModel, Field


class ChargeSchedule(BaseModel):
    """Statutory and broker charge rates for NSE equity intraday."""

    effective_from: date
    name: str
    brokerage_pct: float = 0.001  # 0.1%
    brokerage_cap_inr: float = 20.0  # Lower of Rs 20 or 0.1% per executed order
    stt_sell_pct: float = 0.00025  # 0.025% on sell side only
    nse_txn_pct: float = 0.0000322  # ~0.00322% on both sides
    sebi_turnover_pct: float = 0.000001  # Rs 10 per crore (0.0001%)
    ipft_pct: float = 0.000001  # Nominal NSE IPFT (Rs 10 per crore)
    stamp_duty_buy_pct: float = 0.00003  # 0.003% on buy side only
    gst_pct: float = 0.18  # 18% on brokerage + exchange + SEBI + IPFT


# Verified current Upstox + NSE statutory intraday equity schedule
DEFAULT_SCHEDULES: tuple[ChargeSchedule, ...] = (
    ChargeSchedule(
        effective_from=date(2024, 10, 1),
        name="Upstox_NSE_Intraday_2024_2026",
    ),
)


class CostBreakdown(BaseModel):
    """Itemized transaction costs, slippage, and net P&L for one round-trip trade."""

    gross_pnl: float
    buy_brokerage: float
    sell_brokerage: float
    stt: float
    exchange_txn: float
    sebi_charges: float
    ipft_charges: float
    stamp_duty: float
    gst: float
    total_statutory_and_brokerage: float
    entry_slippage_cost: float
    exit_slippage_cost: float
    spread_cost: float
    total_charges_and_friction: float
    net_pnl: float


class NSECostModel:
    """Computes realistic Indian intraday equity costs, slippage, and spread."""

    def __init__(
        self,
        schedules: tuple[ChargeSchedule, ...] = DEFAULT_SCHEDULES,
        cost_multiplier: float = 1.0,
    ) -> None:
        self._schedules = sorted(schedules, key=lambda s: s.effective_from, reverse=True)
        self.cost_multiplier = float(cost_multiplier)

    def schedule_for_date(self, trade_date: date) -> ChargeSchedule:
        """Return the effective charge schedule for `trade_date`."""
        for sched in self._schedules:
            if trade_date >= sched.effective_from:
                return sched
        return self._schedules[-1]

    def calculate_round_trip(
        self,
        *,
        trade_date: date,
        qty: int,
        entry_price: float,
        exit_price: float,
        entry_slippage_inr: float = 0.0,
        exit_slippage_inr: float = 0.0,
        spread_cost_inr: float = 0.0,
        friction_included_in_prices: bool = False,
    ) -> CostBreakdown:
        """Compute exact gross P&L, itemized Indian taxes/brokerage, and net P&L."""
        sched = self.schedule_for_date(trade_date)
        m = self.cost_multiplier

        buy_val = qty * entry_price
        sell_val = qty * exit_price
        turnover = buy_val + sell_val

        buy_brok = min(sched.brokerage_cap_inr, buy_val * sched.brokerage_pct) * m
        sell_brok = min(sched.brokerage_cap_inr, sell_val * sched.brokerage_pct) * m
        stt = round(sell_val * sched.stt_sell_pct * m, 2)
        exch_txn = turnover * sched.nse_txn_pct * m
        sebi = turnover * sched.sebi_turnover_pct * m
        ipft = turnover * sched.ipft_pct * m
        stamp = round(buy_val * sched.stamp_duty_buy_pct * m, 2)
        gst = (buy_brok + sell_brok + exch_txn + sebi + ipft) * sched.gst_pct

        total_stat = round(
            buy_brok + sell_brok + stt + exch_txn + sebi + ipft + stamp + gst, 2
        )
        friction = round(entry_slippage_inr + exit_slippage_inr + spread_cost_inr, 2)
        gross_pnl = round((exit_price - entry_price) * qty, 2)
        extra_friction = 0.0 if friction_included_in_prices else friction
        net_pnl = round(gross_pnl - total_stat - extra_friction, 2)

        return CostBreakdown(
            gross_pnl=gross_pnl,
            buy_brokerage=round(buy_brok, 2),
            sell_brokerage=round(sell_brok, 2),
            stt=stt,
            exchange_txn=round(exch_txn, 2),
            sebi_charges=round(sebi, 4),
            ipft_charges=round(ipft, 4),
            stamp_duty=stamp,
            gst=round(gst, 2),
            total_statutory_and_brokerage=total_stat,
            entry_slippage_cost=round(entry_slippage_inr, 2),
            exit_slippage_cost=round(exit_slippage_inr, 2),
            spread_cost=round(spread_cost_inr, 2),
            total_charges_and_friction=round(total_stat + friction, 2),
            net_pnl=net_pnl,
        )
