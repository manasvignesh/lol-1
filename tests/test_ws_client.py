"""Tests for Upstox MarketDataStreamerV3 wrapper, reconnection, and message parsing."""

import asyncio
from unittest.mock import MagicMock, patch

from nse_assistant.market.ws_client import UpstoxWebSocketClient, parse_upstox_v3_message


def test_parse_upstox_v3_ltpc_and_full_feed():
    msg = {
        "feeds": {
            "NSE_EQ|INE002A01018": {
                "ltpc": {"ltp": 2950.25, "ltt": "1795751100000", "ltq": "15"}
            },
            "NSE_EQ|INE467B01029": {
                "fullFeed": {
                    "marketFF": {
                        "ltpc": {"ltp": 4120.5, "ltt": "1795751100000", "ltq": "5"},
                        "vtt": "125000",
                    }
                }
            },
        }
    }
    ticks = parse_upstox_v3_message(msg)
    assert len(ticks) == 2
    assert ticks[0].instrument_key == "NSE_EQ|INE002A01018"
    assert ticks[0].ltp == 2950.25
    assert ticks[0].volume_delta == 15
    assert ticks[1].cumulative_volume == 125000


def test_websocket_auto_reconnect_and_status_callbacks():
    mock_api = MagicMock()
    statuses: list[str] = []
    received = []

    with patch("nse_assistant.market.ws_client.MarketDataStreamerV3") as mock_cls:
        streamer = mock_cls.return_value
        client = UpstoxWebSocketClient(
            api_client=mock_api,
            instrument_keys=["NSE_EQ|INE002A01018"],
            mode="ltpc",
            on_tick=received.append,
            on_status=statuses.append,
        )
        streamer.auto_reconnect.assert_called_once_with(True, interval=3, retry_count=20)

        loop = asyncio.new_event_loop()
        client.start(loop)
        client._handle_open()
        client._handle_close()
        client._handle_open()
        client.stop()
        loop.close()

    assert "CONNECTING" in statuses
    assert statuses.count("CONNECTED") == 2
    assert statuses.count("DISCONNECTED") == 2
