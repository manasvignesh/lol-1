"""TA-Lib technical analysis engine with incremental bar caching and warm-up guards."""

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime

import numpy as np
import talib
from pydantic import BaseModel, Field

from nse_assistant.models import CandleBar, Timeframe

ALL_TALIB_PATTERNS: tuple[str, ...] = tuple(
    talib.get_function_groups()["Pattern Recognition"]
)


class IndicatorConfig(BaseModel):
    """Configurable parameters for TA-Lib indicators, volume, and S&R."""

    rsi_period: int = 14
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    ema_fast: int = 9
    ema_mid: int = 20
    ema_slow: int = 50
    sma_period: int = 20
    atr_period: int = 14
    adx_period: int = 14
    bb_period: int = 20
    bb_nbdev: float = 2.0
    volume_avg_period: int = 20
    volume_spike_ratio: float = 1.8
    sr_lookback: int = 20
    min_warmup_bars: int = 50
    enabled_patterns: list[str] | None = None
    min_pattern_strength: int = 100


class IndicatorSnapshot(BaseModel):
    """Latest computed technical indicators for one (instrument, timeframe) on completed bars."""

    instrument_key: str
    timeframe: Timeframe
    ts_ist: datetime
    bar_count: int
    is_warmed_up: bool
    close: float
    high: float
    low: float
    volume: int

    rsi: float | None = None
    macd: float | None = None
    macd_signal: float | None = None
    macd_hist: float | None = None
    ema_fast: float | None = None
    ema_mid: float | None = None
    ema_slow: float | None = None
    sma: float | None = None
    atr: float | None = None
    atr_pct: float | None = None
    adx: float | None = None
    bb_upper: float | None = None
    bb_middle: float | None = None
    bb_lower: float | None = None
    bb_width_pct: float | None = None
    vwap: float | None = None

    relative_volume: float | None = None
    is_volume_spike: bool = False
    support_level: float | None = None
    resistance_level: float | None = None
    breakout_up: bool = False
    breakdown_down: bool = False
    roc_5: float | None = None
    trend_direction: str = "NEUTRAL"
    volatility_state: str = "NORMAL"
    candlestick_patterns: dict[str, int] = Field(default_factory=dict)


def _safe_last(arr: np.ndarray) -> float | None:
    if len(arr) == 0:
        return None
    val = float(arr[-1])
    return None if np.isnan(val) else val


@dataclass
class _VWAPState:
    session_date: date
    cum_pv: float = 0.0
    cum_vol: int = 0


class TechnicalAnalyzer:
    """Computes TA-Lib indicators, candlestick patterns, VWAP, S&R, and volume metrics.

    Only accepts completed candles (`is_complete=True`) and caches snapshots per
    `(instrument_key, timeframe)` so repeated queries do not recompute unchanged bars.
    """

    def __init__(self, config: IndicatorConfig | None = None, max_history: int = 250) -> None:
        self.config = config or IndicatorConfig()
        self.max_history = max_history
        self._bars: dict[tuple[str, Timeframe], deque[CandleBar]] = {}
        self._snapshots: dict[tuple[str, Timeframe], IndicatorSnapshot] = {}
        self._vwap_state: dict[tuple[str, Timeframe], _VWAPState] = {}
        self._pattern_fns: list[tuple[str, object]] = self._resolve_pattern_functions()

    def _resolve_pattern_functions(self) -> list[tuple[str, object]]:
        names = (
            self.config.enabled_patterns
            if self.config.enabled_patterns is not None
            else ALL_TALIB_PATTERNS
        )
        resolved = []
        for name in names:
            fn = getattr(talib, name, None)
            if fn is not None:
                resolved.append((name, fn))
        return resolved

    def preload_bars(self, bars: list[CandleBar]) -> IndicatorSnapshot | None:
        """Warm up analyzer with historical completed bars (oldest -> newest)."""
        snap: IndicatorSnapshot | None = None
        for bar in sorted(bars, key=lambda b: b.ts_ist):
            if bar.is_complete:
                snap = self.update(bar)
        return snap

    def update(self, bar: CandleBar) -> IndicatorSnapshot:
        """Ingest a completed candle bar and compute/cache its IndicatorSnapshot."""
        if not bar.is_complete:
            raise ValueError("TechnicalAnalyzer only accepts completed candles (is_complete=True).")

        slot = (bar.instrument_key, bar.timeframe)
        q = self._bars.setdefault(slot, deque(maxlen=self.max_history))

        # Prevent out-of-order or duplicate bar insertion (no look-ahead / corruption)
        if q and bar.ts_ist <= q[-1].ts_ist:
            cached = self._snapshots.get(slot)
            if cached is not None:
                return cached

        q.append(bar)
        vwap_val = self._update_vwap(slot, bar)
        snap = self._compute_snapshot(list(q), vwap_val)
        self._snapshots[slot] = snap
        return snap

    def get_snapshot(self, instrument_key: str, timeframe: Timeframe) -> IndicatorSnapshot | None:
        """Return latest cached IndicatorSnapshot without recomputation."""
        return self._snapshots.get((instrument_key, timeframe))

    def get_bars(self, instrument_key: str, timeframe: Timeframe) -> list[CandleBar]:
        """Return buffered completed bars for (instrument_key, timeframe)."""
        return list(self._bars.get((instrument_key, timeframe), ()))

    def _update_vwap(self, slot: tuple[str, Timeframe], bar: CandleBar) -> float | None:
        bar_date = bar.ts_ist.date()
        st = self._vwap_state.get(slot)
        if st is None or st.session_date != bar_date:
            st = _VWAPState(session_date=bar_date)
            self._vwap_state[slot] = st
        typical_price = (bar.high + bar.low + bar.close) / 3.0
        st.cum_pv += typical_price * bar.volume
        st.cum_vol += bar.volume
        if st.cum_vol <= 0:
            return bar.close
        return st.cum_pv / st.cum_vol

    def _compute_snapshot(
        self, bars: list[CandleBar], vwap_val: float | None
    ) -> IndicatorSnapshot:
        latest = bars[-1]
        n = len(bars)
        cfg = self.config

        opens = np.array([b.open for b in bars], dtype=np.float64)
        highs = np.array([b.high for b in bars], dtype=np.float64)
        lows = np.array([b.low for b in bars], dtype=np.float64)
        closes = np.array([b.close for b in bars], dtype=np.float64)
        volumes = np.array([b.volume for b in bars], dtype=np.float64)

        is_warmed = n >= cfg.min_warmup_bars

        rsi = _safe_last(talib.RSI(closes, timeperiod=cfg.rsi_period)) if n > cfg.rsi_period else None
        if n >= cfg.macd_slow + cfg.macd_signal:
            m_line, m_sig, m_hist = talib.MACD(
                closes,
                fastperiod=cfg.macd_fast,
                slowperiod=cfg.macd_slow,
                signalperiod=cfg.macd_signal,
            )
            macd, macd_signal, macd_hist = (
                _safe_last(m_line),
                _safe_last(m_sig),
                _safe_last(m_hist),
            )
        else:
            macd = macd_signal = macd_hist = None

        ema_fast = _safe_last(talib.EMA(closes, timeperiod=cfg.ema_fast)) if n >= cfg.ema_fast else None
        ema_mid = _safe_last(talib.EMA(closes, timeperiod=cfg.ema_mid)) if n >= cfg.ema_mid else None
        ema_slow = _safe_last(talib.EMA(closes, timeperiod=cfg.ema_slow)) if n >= cfg.ema_slow else None
        sma = _safe_last(talib.SMA(closes, timeperiod=cfg.sma_period)) if n >= cfg.sma_period else None
        atr = _safe_last(talib.ATR(highs, lows, closes, timeperiod=cfg.atr_period)) if n > cfg.atr_period else None
        adx = _safe_last(talib.ADX(highs, lows, closes, timeperiod=cfg.adx_period)) if n >= cfg.adx_period * 2 else None

        if n >= cfg.bb_period:
            bb_u, bb_m, bb_l = talib.BBANDS(
                closes,
                timeperiod=cfg.bb_period,
                nbdevup=cfg.bb_nbdev,
                nbdevdn=cfg.bb_nbdev,
            )
            bb_upper, bb_middle, bb_lower = (
                _safe_last(bb_u),
                _safe_last(bb_m),
                _safe_last(bb_l),
            )
        else:
            bb_upper = bb_middle = bb_lower = None

        atr_pct = (atr / latest.close * 100.0) if (atr is not None and latest.close > 0) else None
        bb_width_pct = (
            ((bb_upper - bb_lower) / bb_middle * 100.0)
            if (bb_upper is not None and bb_lower is not None and bb_middle and bb_middle > 0)
            else None
        )

        # Relative volume & spike (excludes current bar from baseline average)
        rel_vol: float | None = None
        vol_spike = False
        if n > cfg.volume_avg_period:
            avg_vol = float(np.mean(volumes[-(cfg.volume_avg_period + 1) : -1]))
            if avg_vol > 0:
                rel_vol = latest.volume / avg_vol
                vol_spike = rel_vol >= cfg.volume_spike_ratio

        # Support & resistance from prior completed bars (excludes current bar -> no leakage)
        support_lvl: float | None = None
        resistance_lvl: float | None = None
        breakout_up = False
        breakdown_down = False
        if n > cfg.sr_lookback:
            window_highs = highs[-(cfg.sr_lookback + 1) : -1]
            window_lows = lows[-(cfg.sr_lookback + 1) : -1]
            resistance_lvl = float(np.max(window_highs))
            support_lvl = float(np.min(window_lows))
            breakout_up = latest.close > resistance_lvl
            breakdown_down = latest.close < support_lvl

        roc_5 = _safe_last(talib.ROC(closes, timeperiod=5)) if n > 5 else None

        trend_dir = "NEUTRAL"
        if ema_fast is not None and ema_mid is not None and ema_slow is not None:
            if ema_fast > ema_mid > ema_slow:
                trend_dir = "BULLISH"
            elif ema_fast < ema_mid < ema_slow:
                trend_dir = "BEARISH"

        vol_state = "NORMAL"
        if atr_pct is not None:
            if atr_pct >= 0.8:
                vol_state = "HIGH"
            elif atr_pct <= 0.15:
                vol_state = "LOW"

        patterns: dict[str, int] = {}
        if n >= 5:
            for name, fn in self._pattern_fns:
                val = int(fn(opens, highs, lows, closes)[-1])  # type: ignore[operator]
                if abs(val) >= cfg.min_pattern_strength:
                    patterns[name] = val

        return IndicatorSnapshot(
            instrument_key=latest.instrument_key,
            timeframe=latest.timeframe,
            ts_ist=latest.ts_ist,
            bar_count=n,
            is_warmed_up=is_warmed,
            close=latest.close,
            high=latest.high,
            low=latest.low,
            volume=latest.volume,
            rsi=rsi,
            macd=macd,
            macd_signal=macd_signal,
            macd_hist=macd_hist,
            ema_fast=ema_fast,
            ema_mid=ema_mid,
            ema_slow=ema_slow,
            sma=sma,
            atr=atr,
            atr_pct=atr_pct,
            adx=adx,
            bb_upper=bb_upper,
            bb_middle=bb_middle,
            bb_lower=bb_lower,
            bb_width_pct=bb_width_pct,
            vwap=vwap_val,
            relative_volume=rel_vol,
            is_volume_spike=vol_spike,
            support_level=support_lvl,
            resistance_level=resistance_lvl,
            breakout_up=breakout_up,
            breakdown_down=breakdown_down,
            roc_5=roc_5,
            trend_direction=trend_dir,
            volatility_state=vol_state,
            candlestick_patterns=patterns,
        )
