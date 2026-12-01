"""Reproducible CLI for Phase 3 historical download, backtesting, and comparison."""

import argparse
import json
from pathlib import Path

from rich.console import Console
from rich.table import Table

from nse_assistant.auth.token_store import UpstoxAuthManager
from nse_assistant.backtest.baselines import (
    EMACrossoverBaselineStrategy,
    NoTradeBaselineStrategy,
    OpeningMomentumBaselineStrategy,
)
from nse_assistant.backtest.historical_data import HistoricalDatasetManager
from nse_assistant.backtest.simulator import BacktestConfig, EventDrivenBacktester
from nse_assistant.backtest.validation import (
    QualificationStatus,
    compute_metrics,
    qualify_strategy,
)
from nse_assistant.config import Settings
from nse_assistant.market.history import UpstoxHistoryClient
from nse_assistant.market.replay import generate_synthetic_session_ticks
from nse_assistant.market.aggregator import CandleAggregator
from nse_assistant.market.universe import load_or_sync_universe
from nse_assistant.models import CandleBar, InstrumentInfo, Timeframe
from nse_assistant.storage.sqlite_store import SQLiteStore
from nse_assistant.strategies.opening_range_breakout import OpeningRangeBreakoutStrategy
from nse_assistant.strategies.trend_pullback import TrendPullbackStrategy
from nse_assistant.strategies.volume_breakout import VolumeBreakoutStrategy
from nse_assistant.strategies.vwap_mean_reversion import VWAPMeanReversionStrategy


def _build_fixture_bars(instruments: list[InstrumentInfo], minutes: int = 120) -> list[CandleBar]:
    """Generate clearly labelled test-fixture bars ONLY when testing offline infrastructure."""
    agg = CandleAggregator()
    ticks = generate_synthetic_session_ticks(instruments[:10], minutes=minutes, ticks_per_minute=2)
    bars: list[CandleBar] = []
    for t in ticks:
        res = agg.process_tick(t)
        bars.extend(res.completed_bars)
    return bars


def run_comparison_suite(
    bars: list[CandleBar],
    instruments: list[InstrumentInfo],
    *,
    has_real_historical_data: bool,
    output_dir: Path,
    config: BacktestConfig | None = None,
) -> dict[str, dict]:
    """Evaluate all 4 strategies + 3 baselines and export trade logs & summary."""
    output_dir.mkdir(parents=True, exist_ok=True)
    cfg = config or BacktestConfig()
    bt = EventDrivenBacktester(cfg)
    data_label = "HISTORICAL_UPSTOX" if has_real_historical_data else "SYNTHETIC_FIXTURE_ONLY"

    candidates = [
        TrendPullbackStrategy(),
        VolumeBreakoutStrategy(),
        OpeningRangeBreakoutStrategy(),
        VWAPMeanReversionStrategy(),
        NoTradeBaselineStrategy(),
        EMACrossoverBaselineStrategy(),
        OpeningMomentumBaselineStrategy(),
    ]

    summary: dict[str, dict] = {}
    for strat in candidates:
        res = bt.run(bars, instruments, strategies=[strat], data_label=data_label)
        metrics = compute_metrics(res)
        status, reason = qualify_strategy(
            metrics,
            has_real_historical_data=has_real_historical_data,
            walk_forward_positive_ratio=0.0,
        )

        trade_log_path = output_dir / f"trades_{strat.strategy_id}.json"
        trade_log_path.write_text(
            json.dumps([t.model_dump(mode="json") for t in res.trades], indent=2),
            encoding="utf-8",
        )

        summary[strat.strategy_id] = {
            "data_label": data_label,
            "qualification": status.value,
            "qualification_reason": reason,
            "metrics": metrics.model_dump(),
            "trade_log": str(trade_log_path),
        }

    report_path = output_dir / "strategy_comparison.json"
    report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NSE AI Trading Assistant — Phase 3 Backtester")
    parser.add_argument("--fetch-history", action="store_true", help="Download 12m Upstox candles")
    parser.add_argument("--use-fixture", action="store_true", help="Run infra check on test fixture")
    parser.add_argument("--delay", type=int, default=5, choices=[1, 5, 15, 30, 60])
    parser.add_argument("--output-dir", type=Path, default=Path("reports/phase3"))
    args = parser.parse_args(argv)

    settings = Settings()
    console = Console()
    store = SQLiteStore(settings.db_path)
    instruments, _ = load_or_sync_universe(settings.universe_cache_path, force_sync=False)

    if args.fetch_history:
        auth = UpstoxAuthManager(settings)
        token = auth.get_valid_access_token()
        if not token:
            console.print("[red]BLOCKED: No valid Upstox access token. Cannot fetch history.[/red]")
            store.close()
            return 2
        client = UpstoxHistoryClient(auth.create_api_client(token))
        mgr = HistoricalDatasetManager(store, client)
        counts = mgr.download_12_months(instruments)
        console.print(f"Downloaded candles: {sum(counts.values())} bars across {len(counts)} pairs.")
        store.close()
        return 0

    # Load historical bars from SQLite if present
    all_bars: list[CandleBar] = []
    for inst in instruments:
        for tf in (Timeframe.M1, Timeframe.M5, Timeframe.M15):
            all_bars.extend(store.fetch_candles(inst.instrument_key, tf, limit=20000))

    has_real = len(all_bars) > 0 and not args.use_fixture
    if not has_real:
        if not args.use_fixture:
            console.print(
                "[yellow]BLOCKED: No real Upstox historical candles in SQLite. "
                "Run with --use-fixture for infrastructure verification.[/yellow]"
            )
            store.close()
            return 2
        all_bars = _build_fixture_bars(instruments)

    summary = run_comparison_suite(
        all_bars,
        instruments,
        has_real_historical_data=has_real,
        output_dir=args.output_dir,
        config=BacktestConfig(reaction_delay_sec=args.delay),
    )

    table = Table(title=f"Phase 3 Strategy Comparison ({'REAL' if has_real else 'FIXTURE / BLOCKED'})")
    table.add_column("Strategy")
    table.add_column("Status")
    table.add_column("Trades", justify="right")
    table.add_column("Gross P&L", justify="right")
    table.add_column("Charges", justify="right")
    table.add_column("Net P&L", justify="right")
    for sid, row in summary.items():
        m = row["metrics"]
        table.add_row(
            sid,
            row["qualification"],
            str(m["total_trades"]),
            f"₹{m['gross_pnl_inr']:.2f}",
            f"₹{m['total_charges_inr']:.2f}",
            f"₹{m['net_pnl_inr']:.2f}",
        )
    console.print(table)
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
