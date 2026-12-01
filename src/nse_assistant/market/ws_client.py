"""Upstox MarketDataStreamerV3 WebSocket adapter for 50-stock live tick streaming."""

import asyncio
from datetime import datetime
from typing import Callable

import upstox_client
from upstox_client.feeder.market_data_streamer_v3 import MarketDataStreamerV3

from nse_assistant.models import IST, TickEvent


def parse_upstox_v3_message(message: dict) -> list[TickEvent]:
    """Normalize a decoded Upstox MarketDataFeedV3 message dict into TickEvents."""
    feeds = message.get("feeds") or {}
    now_ist = datetime.now(IST)
    events: list[TickEvent] = []

    for instrument_key, payload in feeds.items():
        if not isinstance(payload, dict):
            continue
        ltpc = payload.get("ltpc")
        if not ltpc and "fullFeed" in payload:
            market_ff = payload["fullFeed"].get("marketFF") or {}
            ltpc = market_ff.get("ltpc")
            vtt = market_ff.get("vtt")
        else:
            vtt = None

        if not ltpc or ltpc.get("ltp") is None:
            continue

        ltt_ms = ltpc.get("ltt")
        if ltt_ms:
            ts = datetime.fromtimestamp(int(ltt_ms) / 1000.0, tz=IST)
        else:
            ts = now_ist

        ltq = int(ltpc.get("ltq") or 0)
        cum_vol = int(vtt) if vtt is not None else None
        events.append(
            TickEvent(
                instrument_key=instrument_key,
                ltp=float(ltpc["ltp"]),
                volume_delta=max(0, ltq),
                cumulative_volume=cum_vol,
                timestamp_ist=ts,
                sequence_id=str(ltt_ms or ""),
            )
        )
    return events


class UpstoxWebSocketClient:
    """Async bridge around Upstox MarketDataStreamerV3 with auto-reconnect."""

    def __init__(
        self,
        api_client: upstox_client.ApiClient,
        instrument_keys: list[str],
        mode: str = "ltpc",
        on_tick: Callable[[TickEvent], None] | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self._streamer = MarketDataStreamerV3(
            api_client=api_client,
            instrumentKeys=instrument_keys,
            mode=mode,
        )
        self._streamer.auto_reconnect(True, interval=3, retry_count=20)
        self._on_tick = on_tick
        self._on_status = on_status
        self._loop: asyncio.AbstractEventLoop | None = None

        self._streamer.on("open", self._handle_open)
        self._streamer.on("message", self._handle_message)
        self._streamer.on("error", self._handle_error)
        self._streamer.on("close", self._handle_close)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """Connect WebSocket and bridge incoming ticks to the asyncio loop."""
        self._loop = loop
        self._emit_status("CONNECTING")
        self._streamer.connect()

    def stop(self) -> None:
        """Gracefully disconnect the WebSocket streamer."""
        try:
            self._streamer.disconnect()
        finally:
            self._emit_status("DISCONNECTED")

    def _emit_status(self, status: str) -> None:
        if self._on_status:
            if self._loop and self._loop.is_running():
                self._loop.call_soon_threadsafe(self._on_status, status)
            else:
                self._on_status(status)

    def _handle_open(self) -> None:
        self._emit_status("CONNECTED")

    def _handle_close(self, *args) -> None:
        self._emit_status("DISCONNECTED")

    def _handle_error(self, error) -> None:
        self._emit_status(f"ERROR:{error}")

    def _handle_message(self, message: dict) -> None:
        if not self._on_tick:
            return
        for tick in parse_upstox_v3_message(message):
            if self._loop and self._loop.is_running():
                self._loop.call_soon_threadsafe(self._on_tick, tick)
            else:
                self._on_tick(tick)
