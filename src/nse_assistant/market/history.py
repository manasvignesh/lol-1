"""Historical and intraday candle retrieval via Upstox HistoryV3Api."""

import time
from datetime import date, datetime, timedelta

import upstox_client

from nse_assistant.models import IST, CandleBar, Timeframe


def _tf_to_upstox_unit_interval(tf: Timeframe) -> tuple[str, int]:
    return "minutes", tf.minutes


def _parse_upstox_candles(
    instrument_key: str, timeframe: Timeframe, raw_candles: list[list]
) -> list[CandleBar]:
    """Convert Upstox [timestamp, open, high, low, close, volume, oi] rows to CandleBar."""
    bars: list[CandleBar] = []
    for row in raw_candles:
        if len(row) < 6:
            continue
        ts = datetime.fromisoformat(str(row[0])).astimezone(IST)
        bars.append(
            CandleBar(
                instrument_key=instrument_key,
                timeframe=timeframe,
                ts_ist=ts,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=int(row[5]),
                tick_count=0,
                is_complete=True,
            )
        )
    bars.sort(key=lambda b: b.ts_ist)
    return bars


class UpstoxHistoryClient:
    """Fetches historical & intraday NSE candles with month-chunking and rate-limit retry."""

    def __init__(self, api_client: upstox_client.ApiClient, max_retries: int = 3) -> None:
        self._api = upstox_client.HistoryV3Api(api_client)
        self._max_retries = max_retries

    def fetch_historical_candles(
        self,
        instrument_key: str,
        timeframe: Timeframe,
        from_date: date,
        to_date: date,
    ) -> list[CandleBar]:
        """Fetch historical candles in <=28-day chunks (Upstox 1-15m API limit is 1 month)."""
        unit, interval = _tf_to_upstox_unit_interval(timeframe)
        all_bars: list[CandleBar] = []
        cursor = from_date
        while cursor <= to_date:
            chunk_end = min(cursor + timedelta(days=27), to_date)
            raw = self._call_with_retry(
                self._api.get_historical_candle_data1,
                instrument_key,
                unit,
                interval,
                chunk_end.isoformat(),
                cursor.isoformat(),
            )
            candles = getattr(getattr(raw, "data", None), "candles", []) or []
            all_bars.extend(_parse_upstox_candles(instrument_key, timeframe, candles))
            cursor = chunk_end + timedelta(days=1)
        all_bars.sort(key=lambda b: b.ts_ist)
        return all_bars

    def fetch_intraday_candles(
        self, instrument_key: str, timeframe: Timeframe
    ) -> list[CandleBar]:
        """Fetch current trading day's intraday candles for gap recovery / warm-up."""
        unit, interval = _tf_to_upstox_unit_interval(timeframe)
        raw = self._call_with_retry(
            self._api.get_intra_day_candle_data,
            instrument_key,
            unit,
            interval,
        )
        candles = getattr(getattr(raw, "data", None), "candles", []) or []
        return _parse_upstox_candles(instrument_key, timeframe, candles)

    def _call_with_retry(self, fn, *args):
        delay = 0.5
        for attempt in range(self._max_retries):
            try:
                return fn(*args)
            except Exception as exc:
                if attempt == self._max_retries - 1:
                    raise
                if "429" in str(exc) or "rate" in str(exc).lower():
                    time.sleep(delay)
                    delay *= 2
                else:
                    time.sleep(0.25)
        raise RuntimeError("Unreachable retry state")
