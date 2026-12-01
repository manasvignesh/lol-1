"""Full 50-stock offline simulated trading session across multiple capital & risk configs."""

import time
from datetime import date, datetime, timedelta
from pathlib import Path

from nse_assistant.analysis.pipeline import AnalysisPipeline
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.market.aggregator import CandleAggregator
from nse_assistant.market.replay import generate_synthetic_session_ticks
from nse_assistant.market.universe import default_fallback_universe
from nse_assistant.models import IST
from nse_assistant.risk.daily_config import DailyTradingConfig
from nse_assistant.risk.engine import RiskAndExitEngine
from nse_assistant.storage.sqlite_store import SQLiteStore
from nse_assistant.strategies.base import TradeDirection


def test_50_stock_simulated_session_multiple_configs(tmp_path: Path):
    instruments = default_fallback_universe()
    ticks = generate_synthetic_session_ticks(instruments, minutes=30, ticks_per_minute=2)
    agg = CandleAggregator()
    pipeline = AnalysisPipeline()

    for idx, (cap, risk_pct) in enumerate([(25_000.0, 1.0), (500_000.0, 1.5)]):
        store = SQLiteStore(tmp_path / f"sim_{idx}.db")
        day = ticks[0].timestamp_ist.date()
        cfg = DailyTradingConfig(
            session_date=day,
            daily_capital_inr=cap,
            risk_per_trade_pct=risk_pct,
            max_simultaneous_positions=3,
            max_daily_trades=5,
            mode="research_paper",
        )
        risk_eng = RiskAndExitEngine(store, cfg)
        t_start = time.perf_counter()

        latest_prices: dict[str, float] = {}
        for t in ticks:
            latest_prices[t.instrument_key] = t.ltp
            res = agg.process_tick(t)
            if res.completed_bars:
                pipeline.process_completed_bars(
                    res.completed_bars, instruments, DataFreshness.REPLAY, t.timestamp_ist
                )
            risk_eng.monitor_positions(latest_prices, t.timestamp_ist)

        # Inject one synthetic research candidate to exercise end-to-end allocation & EOD close
        ts_last = ticks[-1].timestamp_ist
        px = latest_prices[instruments[0].instrument_key]
        cand = OpportunityCandidate(
            symbol=instruments[0].symbol,
            instrument_key=instruments[0].instrument_key,
            strategy_id="trend_pullback",
            direction=TradeDirection.LONG,
            detected_at_ist=ts_last,
            data_freshness=DataFreshness.REPLAY,
            entry_range=(px, px),
            stop_loss=round(px * 0.99, 2),
            target=round(px * 1.02, 2),
            gross_rr_ratio=2.0,
            market_context={"sector": instruments[0].sector},
            ranking_score=75.0,
            explanation="Simulated research test",
            expires_at_ist=ts_last + timedelta(minutes=10),
            invalidation_condition="SL",
            invalidation_price=round(px * 0.99, 2),
        )
        dec, pos = risk_eng.evaluate_and_reserve(cand, ts_last)
        if dec.eligible and pos is not None:
            risk_eng.positions.confirm_entry(
                pos.position_id, actual_entry_price=px, actual_qty=pos.proposed_qty, now_ist=ts_last
            )
            eod_ts = datetime.combine(day, cfg.trading_end_ist, tzinfo=IST)
            exits = risk_eng.monitor_positions(latest_prices, eod_ts)
            assert any(e.trigger_reason == "EOD_CLOSURE_REMINDER" for e in exits)
            risk_eng.positions.confirm_exit(
                pos.position_id, actual_exit_price=px, exit_reason="EOD_CLOSE", now_ist=eod_ts
            )

        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
        assert elapsed_ms < 10_000.0
        assert risk_eng.ledger.verify_invariant() is True

        rej_p, led_p = risk_eng.export_reports(Path("reports/phase4") / f"cfg_{int(cap)}")
        assert rej_p.exists() and led_p.exists()
        store.close()
