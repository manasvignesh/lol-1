"""One-command CLI entrypoint with live terminal monitoring and graceful shutdown."""

import argparse
import asyncio
import signal
import sys

from rich.console import Console
from rich.live import Live

from nse_assistant.auth.token_store import UpstoxAuthManager
from nse_assistant.config import Settings
from nse_assistant.engine import MarketMonitorEngine
from nse_assistant.market.universe import load_or_sync_universe
from nse_assistant.monitor.terminal import print_health_snapshot, render_health_panel
from nse_assistant.risk.daily_config import DailyConfigManager
from nse_assistant.storage.sqlite_store import SQLiteStore


async def _run_with_terminal(engine: MarketMonitorEngine, mode: str, minutes: int, speed: float) -> None:
    console = Console()
    stop_ui = asyncio.Event()

    async def _ui_loop(live: Live) -> None:
        while not stop_ui.is_set():
            live.update(render_health_panel(engine.snapshot_health()))
            await asyncio.sleep(0.5)
        live.update(render_health_panel(engine.snapshot_health()))

    with Live(render_health_panel(engine.snapshot_health()), console=console, refresh_per_second=2) as live:
        ui_task = asyncio.create_task(_ui_loop(live))
        try:
            if mode == "live":
                await engine.run_live()
            else:
                await engine.run_replay(minutes=minutes, speed=speed)
        finally:
            stop_ui.set()
            await ui_task


def cli(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `nse-assistant`."""
    parser = argparse.ArgumentParser(description="NSE AI Trading Assistant — Phase 1 Monitor")
    parser.add_argument(
        "--mode",
        choices=["live", "replay", "auth", "sync-universe", "config"],
        default=None,
        help="Execution mode (defaults to NSE_ASSISTANT_MODE or replay)",
    )
    parser.add_argument("--replay-minutes", type=int, default=5, help="Minutes of synthetic replay")
    parser.add_argument("--replay-speed", type=float, default=30.0, help="Replay speed multiplier")
    args = parser.parse_args(argv)

    settings = Settings()
    mode = args.mode or settings.mode
    console = Console()

    if mode == "auth":
        auth = UpstoxAuthManager(settings)
        url = auth.build_login_url()
        console.print(f"[bold]Open Upstox OAuth URL:[/bold] {url}")
        code = input("Paste authorization code: ").strip()
        tok = auth.exchange_code(code)
        console.print(f"[green]Token saved. Expires at {tok.expires_at_ist.isoformat()}[/green]")
        return 0

    if mode == "sync-universe":
        instruments, src = load_or_sync_universe(settings.universe_cache_path, force_sync=True)
        console.print(f"Resolved {len(instruments)} instruments (source={src}).")
        return 0

    if mode == "config":
        store = SQLiteStore(settings.db_path)
        cfg = DailyConfigManager(store).interactive_morning_prompt(console=console)
        console.print(f"[green]Saved daily config for {cfg.session_date} ({cfg.mode}).[/green]")
        store.close()
        return 0

    settings.mode = mode  # type: ignore[assignment]
    engine = MarketMonitorEngine(settings)
    engine.initialize(sync_universe=False)

    def _handle_signal(signum, frame) -> None:
        engine.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    try:
        asyncio.run(_run_with_terminal(engine, mode, args.replay_minutes, args.replay_speed))
    except KeyboardInterrupt:
        pass
    finally:
        print_health_snapshot(engine.snapshot_health(), console=console)
        engine.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
