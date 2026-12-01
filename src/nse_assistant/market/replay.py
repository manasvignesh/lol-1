"""Offline market replay engine for development and testing outside NSE market hours."""

import asyncio
import math
from datetime import datetime, time, timedelta
from typing import AsyncIterator

from nse_assistant.models import IST, InstrumentInfo, TickEvent


def generate_synthetic_session_ticks(
    instruments: list[InstrumentInfo],
    session_date: datetime | None = None,
    minutes: int = 20,
    ticks_per_minute: int = 4,
) -> list[TickEvent]:
    """Generate deterministic IST intraday ticks for all 50 instruments for offline replay."""
    base_day = (session_date or datetime.now(IST)).date()
    start_dt = datetime.combine(base_day, time(9, 15, 0), tzinfo=IST)
    ticks: list[TickEvent] = []
    step_sec = 60 // ticks_per_minute

    for minute_idx in range(minutes):
        for sub_idx in range(ticks_per_minute):
            ts = start_dt + timedelta(minutes=minute_idx, seconds=sub_idx * step_sec)
            for idx, inst in enumerate(instruments):
                base_price = 500.0 + (idx * 45.0)
                wave = math.sin((minute_idx * ticks_per_minute + sub_idx + idx) * 0.25) * 2.5
                ltp = round(base_price + wave, 2)
                ticks.append(
                    TickEvent(
                        instrument_key=inst.instrument_key,
                        ltp=ltp,
                        volume_delta=100 + (idx % 7) * 25,
                        timestamp_ist=ts,
                        sequence_id=f"replay-{minute_idx}-{sub_idx}-{idx}",
                    )
                )
    return ticks


async def stream_replay_ticks(
    ticks: list[TickEvent],
    speed: float = 0.0,
    stop_event: asyncio.Event | None = None,
) -> AsyncIterator[TickEvent]:
    """Yield replay ticks at the requested speed (speed=0.0 means unthrottled)."""
    prev_ts: datetime | None = None
    for tick in ticks:
        if stop_event and stop_event.is_set():
            break
        if speed > 0.0 and prev_ts is not None:
            delta = (tick.timestamp_ist - prev_ts).total_seconds()
            if delta > 0:
                await asyncio.sleep(min(delta / speed, 0.5))
        prev_ts = tick.timestamp_ist
        yield tick
