"""Phase 6.3 Step 1: Trade-level forensics strictly on TRAIN split (2025-12-05..2026-07-09)."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from nse_assistant.backtest.simulator import BacktestConfig, TradeRecord
from scripts.phase6_2_revalidate import (
    DB_PATH,
    _compute_split_dates,
    _load_bars_for_date_range,
    _load_universe_and_sector_map,
    run_shared_ta_suite,
)

OUT_DIR = Path("reports/phase6_3/forensics")
ACTIVE_KEYS = [
    "trend_pullback",
    "volume_breakout",
    "opening_range_breakout",
    "vwap_mean_reversion",
    "baseline_ema_crossover",
    "baseline_opening_momentum",
]


def _bucket_stats(rows: list[dict], key: str) -> dict[str, dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[str(r[key])].append(r)
    out: dict[str, dict] = {}
    for k, items in sorted(groups.items(), key=lambda kv: sum(x["net_pnl"] for x in kv[1])):
        n = len(items)
        wins = [x["net_pnl"] for x in items if x["net_pnl"] > 0]
        losses = [x["net_pnl"] for x in items if x["net_pnl"] <= 0]
        gross_sum = sum(x["gross_pnl"] for x in items)
        net_sum = sum(x["net_pnl"] for x in items)
        fric_sum = sum(x["total_charges_and_friction"] for x in items)
        pf = round(sum(wins) / abs(sum(losses)), 3) if losses and sum(losses) != 0 else (999.0 if wins else 0.0)
        out[k] = {
            "trades": n,
            "win_rate_pct": round(len(wins) / n * 100.0, 2) if n else 0.0,
            "gross_pnl_inr": round(gross_sum, 2),
            "charges_and_friction_inr": round(fric_sum, 2),
            "net_pnl_inr": round(net_sum, 2),
            "expectancy_net_inr": round(net_sum / n, 2) if n else 0.0,
            "expectancy_gross_inr": round(gross_sum / n, 2) if n else 0.0,
            "profit_factor": pf,
            "avg_target_dist_pct": round(sum(x["target_dist_pct"] for x in items) / n, 4),
            "avg_sl_dist_pct": round(sum(x["sl_dist_pct"] for x in items) / n, 4),
            "avg_hold_min": round(sum(x["holding_minutes"] for x in items) / n, 2),
        }
    return out


def _time_bucket(ts: datetime) -> str:
    hhmm = ts.hour * 100 + ts.minute
    if hhmm < 945:
        return "09:15-09:44"
    if hhmm < 1030:
        return "09:45-10:29"
    if hhmm < 1200:
        return "10:30-11:59"
    if hhmm < 1330:
        return "12:00-13:29"
    if hhmm < 1445:
        return "13:30-14:44"
    return "14:45-15:20"


def _trade_to_dict(t: TradeRecord, sector_map: dict[str, str], ctx: dict) -> dict:
    hold_min = round((t.exit_ts_ist - t.entry_ts_ist).total_seconds() / 60.0, 2)
    tgt_pct = round(abs(t.target - t.entry_price) / t.entry_price * 100.0, 4) if t.entry_price > 0 else 0.0
    sl_pct = round(abs(t.entry_price - t.stop_loss) / t.entry_price * 100.0, 4) if t.entry_price > 0 else 0.0
    c = t.costs
    return {
        "strategy_id": t.strategy_id,
        "symbol": t.symbol,
        "sector": sector_map.get(t.symbol, "UNKNOWN"),
        "entry_ts_ist": t.entry_ts_ist.isoformat(),
        "exit_ts_ist": t.exit_ts_ist.isoformat(),
        "time_bucket": _time_bucket(t.entry_ts_ist),
        "holding_minutes": hold_min,
        "exit_reason": t.exit_reason.value,
        "qty": t.qty,
        "entry_price": t.entry_price,
        "exit_price": t.exit_price,
        "stop_loss": t.stop_loss,
        "target": t.target,
        "target_dist_pct": tgt_pct,
        "sl_dist_pct": sl_pct,
        "capital_allocated": t.capital_allocated,
        "gross_pnl": c.gross_pnl,
        "net_pnl": c.net_pnl,
        "total_statutory_and_brokerage": c.total_statutory_and_brokerage,
        "total_charges_and_friction": c.total_charges_and_friction,
        "market_regime": ctx.get("regime", "UNKNOWN"),
        "nifty_direction": ctx.get("nifty_direction", "UNKNOWN"),
        "mtf_alignment": ctx.get("mtf_alignment", "UNKNOWN"),
        "ranking_score": ctx.get("ranking_score", 0.0),
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    instruments, sector_map = _load_universe_and_sector_map()
    train_d, _, _ = _compute_split_dates(DB_PATH)
    print(f"[FORENSICS] Loading TRAIN {train_d[0]}..{train_d[-1]} ({len(train_d)} days)...", flush=True)
    train_bars = _load_bars_for_date_range(DB_PATH, train_d[0], train_d[-1])

    # Run shared TA engine AND capture candidate context at entry by monkeypatching _OpenPosition init or replaying cleanly:
    from nse_assistant.backtest import simulator as sim_mod

    captured_ctx: dict[tuple[str, str, datetime], dict] = {}
    orig_close = sim_mod.EventDrivenBacktester._close_position

    def _wrapped_close(self, pos, exit_ts, raw_exit_price, reason):
        rec, cap_back = orig_close(self, pos, exit_ts, raw_exit_price, reason)
        mc = dict(pos.candidate.market_context)
        mc["ranking_score"] = pos.candidate.ranking_score
        captured_ctx[(rec.strategy_id, rec.instrument_key, rec.entry_ts_ist)] = mc
        return rec, cap_back

    sim_mod.EventDrivenBacktester._close_position = _wrapped_close  # type: ignore[method-assign]
    try:
        cfg = BacktestConfig(
            initial_capital=100_000.0,
            risk_per_trade_pct=1.0,
            max_simultaneous_positions=3,
            reaction_delay_sec=5,
            slippage_pct=0.05,
            half_spread_pct=0.025,
            cost_multiplier=1.0,
            long_only=True,
        )
        results = run_shared_ta_suite(
            train_bars, instruments, ACTIVE_KEYS, cfg, data_label="TRAIN_FORENSICS"
        )
    finally:
        sim_mod.EventDrivenBacktester._close_position = orig_close  # type: ignore[method-assign]

    all_rows: list[dict] = []
    forensics_summary: dict[str, dict] = {}

    for k in ACTIVE_KEYS:
        res = results[k]
        rows = [
            _trade_to_dict(
                t,
                sector_map,
                captured_ctx.get((t.strategy_id, t.instrument_key, t.entry_ts_ist), {}),
            )
            for t in res.trades
        ]
        all_rows.extend(rows)

        # Save per-strategy train trades CSV
        csv_path = OUT_DIR / f"train_trades_{k}.csv"
        if rows:
            with csv_path.open("w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)

        forensics_summary[k] = {
            "total_trades": len(rows),
            "by_exit_reason": _bucket_stats(rows, "exit_reason"),
            "by_time_bucket": _bucket_stats(rows, "time_bucket"),
            "by_market_regime": _bucket_stats(rows, "market_regime"),
            "by_nifty_direction": _bucket_stats(rows, "nifty_direction"),
            "by_mtf_alignment": _bucket_stats(rows, "mtf_alignment"),
            "by_sector": _bucket_stats(rows, "sector"),
            "by_stock": _bucket_stats(rows, "symbol"),
        }
        print(
            f"[TRAIN FORENSICS] {k:26s} | trades={len(rows):4d} | "
            f"avg_tgt%={sum(r['target_dist_pct'] for r in rows)/max(1,len(rows)):.3f}% | "
            f"avg_sl%={sum(r['sl_dist_pct'] for r in rows)/max(1,len(rows)):.3f}%",
            flush=True,
        )

    forensics_summary["_combined_all_active"] = {
        "total_trades": len(all_rows),
        "by_strategy": _bucket_stats(all_rows, "strategy_id"),
        "by_exit_reason": _bucket_stats(all_rows, "exit_reason"),
        "by_time_bucket": _bucket_stats(all_rows, "time_bucket"),
        "by_market_regime": _bucket_stats(all_rows, "market_regime"),
        "by_nifty_direction": _bucket_stats(all_rows, "nifty_direction"),
        "by_mtf_alignment": _bucket_stats(all_rows, "mtf_alignment"),
    }

    (OUT_DIR / "train_forensics_summary.json").write_text(
        json.dumps(forensics_summary, indent=2), encoding="utf-8"
    )
    print("[FORENSICS DONE] Exported TRAIN trade-level diagnostics.", flush=True)


if __name__ == "__main__":
    main()
