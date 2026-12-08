"""Phase 6.2 Full Nifty 50 + Index 12-month historical acquisition and integrity audit."""

from __future__ import annotations

import gzip
import json
import shutil
from datetime import date, datetime
from pathlib import Path

import httpx

from nse_assistant.auth.token_store import UpstoxAuthManager
from nse_assistant.backtest.historical_data import HistoricalDatasetManager, audit_candle_integrity
from nse_assistant.config import Settings
from nse_assistant.market.calendar import NSECalendar
from nse_assistant.market.history import UpstoxHistoryClient
from nse_assistant.market.universe import UPSTOX_NSE_INSTRUMENTS_URL, load_or_sync_universe
from nse_assistant.models import IST, CandleBar, InstrumentInfo, Timeframe
from nse_assistant.storage.sqlite_store import SQLiteStore

PHASE6_1_DB = Path("data/nse_historical_12m.db")
PHASE6_2_DB = Path("data/nse_historical_50_12m.db")
UNIVERSE_CACHE = Path("data/nifty50_universe.json")
OUT_INTEGRITY_JSON = Path("reports/phase6_2/dataset_integrity.json")
END_DATE = date(2026, 11, 30)


def verify_nifty_index_from_master() -> dict:
    """Independently verify NSE_INDEX|Nifty 50 instrument metadata from Upstox master."""
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        resp = client.get(UPSTOX_NSE_INSTRUMENTS_URL)
        resp.raise_for_status()
        records = json.loads(gzip.decompress(resp.content).decode("utf-8"))
    for rec in records:
        if rec.get("segment") == "NSE_INDEX" and rec.get("instrument_key") == "NSE_INDEX|Nifty 50":
            return {
                "verified": True,
                "segment": rec.get("segment"),
                "name": rec.get("name"),
                "exchange": rec.get("exchange"),
                "instrument_type": rec.get("instrument_type"),
                "instrument_key": rec.get("instrument_key"),
                "exchange_token": rec.get("exchange_token"),
                "trading_symbol": rec.get("trading_symbol"),
            }
    raise RuntimeError("NSE_INDEX|Nifty 50 could not be independently verified in Upstox master.")


def main() -> None:
    OUT_INTEGRITY_JSON.parent.mkdir(parents=True, exist_ok=True)
    if not PHASE6_2_DB.exists() and PHASE6_1_DB.exists():
        PHASE6_2_DB.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PHASE6_1_DB, PHASE6_2_DB)
        print(f"[INIT] Seeded {PHASE6_2_DB} from untouched {PHASE6_1_DB}", flush=True)

    settings = Settings()
    auth = UpstoxAuthManager(settings)
    api_client = auth.create_api_client()
    history_client = UpstoxHistoryClient(api_client, max_retries=5)

    # 1. Verify universe and index independently
    instruments, universe_source = load_or_sync_universe(UNIVERSE_CACHE, force_sync=True)
    index_meta = verify_nifty_index_from_master()
    index_inst = InstrumentInfo(
        symbol="NIFTY 50",
        name=str(index_meta["name"]),
        isin="",
        instrument_key=str(index_meta["instrument_key"]),
        sector="INDEX",
        exchange="NSE_INDEX",
    )
    print(f"[MASTER] Universe={len(instruments)} ({universe_source}), Index={index_meta['instrument_key']} verified", flush=True)

    store = SQLiteStore(PHASE6_2_DB)
    store.upsert_instruments([*instruments, index_inst])
    manager = HistoricalDatasetManager(store, history_client, request_pause_sec=0.12)

    all_targets = [index_inst, *instruments]
    unavailable: list[dict[str, str]] = []
    acquired_at = datetime.now(IST).isoformat()

    for idx, inst in enumerate(all_targets, start=1):
        try:
            counts = manager.download_12_months(
                [inst],
                timeframes=(Timeframe.M1, Timeframe.M5, Timeframe.M15),
                end_date=END_DATE,
                months=12,
            )
            print(f"[{idx:02d}/{len(all_targets)}] {inst.symbol} ({inst.instrument_key}) -> {counts}", flush=True)
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            print(f"[{idx:02d}/{len(all_targets)}] FAILED {inst.symbol}: {err}", flush=True)
            unavailable.append({"symbol": inst.symbol, "instrument_key": inst.instrument_key, "error": err})

    # Record acquisition metadata inside SQLite WAL store
    meta = {
        "acquired_at_ist": acquired_at,
        "completed_at_ist": datetime.now(IST).isoformat(),
        "source": "Upstox HistoryV3Api + NSE.json.gz master + NSE India Nifty 50 list",
        "universe_source": universe_source,
        "end_date": END_DATE.isoformat(),
        "months": 12,
        "index_verification": index_meta,
        "survivorship_bias_label": "CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT",
        "unavailable_symbols": unavailable,
    }
    store.set_state("phase6_2_acquisition_meta", json.dumps(meta), datetime.now(IST))

    # 2. Full integrity audit across all 51 instruments x 3 timeframes
    cal = NSECalendar()
    per_series: list[dict] = []
    total_bars_all = 0
    total_dups = 0
    total_missing = 0
    total_jumps = 0
    zero_bar_series: list[str] = []

    for inst in all_targets:
        for tf in (Timeframe.M1, Timeframe.M5, Timeframe.M15):
            rows = store._conn.execute(
                """
                SELECT instrument_key, timeframe, ts_ist, open, high, low, close, volume, tick_count, is_complete
                FROM candles
                WHERE instrument_key = ? AND timeframe = ?
                ORDER BY ts_ist ASC
                """,
                (inst.instrument_key, tf.value),
            ).fetchall()
            bars = [
                CandleBar(
                    instrument_key=r["instrument_key"],
                    timeframe=Timeframe(r["timeframe"]),
                    ts_ist=datetime.fromisoformat(r["ts_ist"]),
                    open=float(r["open"]),
                    high=float(r["high"]),
                    low=float(r["low"]),
                    close=float(r["close"]),
                    volume=int(r["volume"]),
                    tick_count=int(r["tick_count"]),
                    is_complete=bool(r["is_complete"]),
                )
                for r in rows
            ]
            rep = audit_candle_integrity(bars, calendar=cal, jump_threshold_pct=18.0)
            total_bars_all += rep.total_bars
            total_dups += rep.duplicate_timestamps
            total_missing += rep.missing_intervals
            total_jumps += len(rep.abnormal_discontinuities)
            if rep.total_bars == 0:
                zero_bar_series.append(f"{inst.symbol}:{tf.value}")
            per_series.append(
                {
                    "symbol": inst.symbol,
                    "instrument_key": inst.instrument_key,
                    "sector": inst.sector,
                    "timeframe": tf.value,
                    "total_bars": rep.total_bars,
                    "first_ts_ist": bars[0].ts_ist.isoformat() if bars else None,
                    "last_ts_ist": bars[-1].ts_ist.isoformat() if bars else None,
                    "trading_days": len({b.ts_ist.date() for b in bars}),
                    "duplicate_timestamps": rep.duplicate_timestamps,
                    "out_of_order_bars": rep.out_of_order_bars,
                    "missing_intervals": rep.missing_intervals,
                    "abnormal_discontinuities": rep.abnormal_discontinuities[:10],
                    "abnormal_discontinuity_count": len(rep.abnormal_discontinuities),
                }
            )

    summary = {
        **meta,
        "total_instruments_targeted": len(all_targets),
        "total_series_audited": len(per_series),
        "total_bars_across_all_timeframes": total_bars_all,
        "total_duplicate_timestamps": total_dups,
        "total_missing_intervals": total_missing,
        "total_abnormal_discontinuities": total_jumps,
        "zero_bar_series": zero_bar_series,
        "series": per_series,
    }
    OUT_INTEGRITY_JSON.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    store.close()
    print(
        f"[AUDIT DONE] total_bars={total_bars_all}, dups={total_dups}, "
        f"missing={total_missing}, jumps={total_jumps}, unavailable={len(unavailable)}",
        flush=True,
    )


if __name__ == "__main__":
    main()
