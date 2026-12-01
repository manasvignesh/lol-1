"""Clean terminal-based monitoring dashboard using Rich."""

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from nse_assistant.models import FeedStatus, SystemHealth


def render_health_panel(health: SystemHealth) -> Panel:
    """Render a compact terminal status panel for headless monitoring."""
    status_color = {
        FeedStatus.CONNECTED: "green",
        FeedStatus.REPLAY: "cyan",
        FeedStatus.CONNECTING: "yellow",
        FeedStatus.RECOVERING: "yellow",
        FeedStatus.STALE: "red",
        FeedStatus.DISCONNECTED: "red",
    }.get(health.feed_status, "white")

    table = Table.grid(padding=(0, 2))
    table.add_column(style="bold dim", justify="right")
    table.add_column()
    table.add_column(style="bold dim", justify="right")
    table.add_column()

    last_tick = health.last_tick_ist.strftime("%H:%M:%S IST") if health.last_tick_ist else "—"
    table.add_row(
        "Mode:",
        health.mode.upper(),
        "Feed Status:",
        f"[{status_color}]{health.feed_status.value}[/{status_color}]",
    )
    table.add_row(
        "NSE Session:",
        health.session_state.value,
        "Last Tick:",
        last_tick,
    )
    table.add_row(
        "Monitored:",
        f"{health.monitored_count} instruments",
        "Active / Stale:",
        f"{health.active_instruments} / {health.stale_instruments}",
    )
    table.add_row(
        "Incoming Rate:",
        f"{health.ticks_per_sec:.1f} ticks/s",
        "Total Ticks:",
        f"{health.ticks_received:,}",
    )
    table.add_row(
        "Candles Emitted:",
        f"{health.candles_emitted:,}",
        "Gaps Recovered:",
        f"{health.gaps_recovered:,}",
    )
    table.add_row(
        "Dropped (Dup / OOO):",
        f"{health.duplicates_dropped} / {health.out_of_order_dropped}",
        "Reconnects:",
        f"{health.reconnect_count}",
    )
    table.add_row(
        "Memory RSS:",
        f"{health.memory_mb:.1f} MB",
        "Avg Tick Latency:",
        f"{health.avg_tick_latency_ms:.3f} ms",
    )
    table.add_row(
        "Active / Qualified:",
        f"{health.active_signals} / {health.qualified_signals}",
        "Analysis Latency:",
        f"{health.analysis_latency_ms:.2f} ms",
    )

    return Panel(
        table,
        title="[bold]NSE AI Trading Assistant — Phase 1 Monitor[/bold]",
        border_style=status_color,
    )


def print_health_snapshot(health: SystemHealth, console: Console | None = None) -> None:
    """Print one health panel snapshot to the terminal."""
    (console or Console()).print(render_health_panel(health))
