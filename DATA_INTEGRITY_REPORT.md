# Phase 6.2 Historical Data Integrity Report (Full Nifty 50 + Nifty 50 Index)

> **Date:** 2026-12-01  
> **Database:** `data/nse_historical_50_12m.db` (SQLite WAL; original Phase 6.1 `data/nse_historical_12m.db` preserved untouched)  
> **Machine Report:** [dataset_integrity.json](file:///c:/Users/Manas/OneDrive/Documents/trading/reports/phase6_2/dataset_integrity.json)  
> **Survivorship Bias Disclosure:** **`CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT`**

---

## 1. Universe & Index Verification Summary

* **Equity Universe (`50` stocks):** Resolved live via NSE India Nifty 50 constituent list matched against Upstox's official `NSE.json.gz` instrument master (`NSE_EQ`, segment `EQ`), stored in [nifty50_universe.json](file:///c:/Users/Manas/OneDrive/Documents/trading/data/nifty50_universe.json).
* **Index Verification (`NSE_INDEX|Nifty 50`):** Independently verified directly against Upstox `NSE.json.gz` master (`segment = "NSE_INDEX"`, `name = "Nifty 50"`, `exchange = "NSE"`, `instrument_type = "INDEX"`, `exchange_token = "26000"`, `trading_symbol = "NIFTY"`).
* **Historical Source:** Upstox `HistoryV3Api` via resumable `HistoricalDatasetManager` (`1m`, `5m`, `15m`, chunked <=28 days with `max_retries=5` exponential backoff & `0.12s` pause).
* **Target Window:** 12-month window ending `2026-11-30` (`2025-12-05` to `2026-11-30`, excluding mid-session `2026-12-01`).

---

## 2. Corpus-Wide Audit Totals

| Metric | Value | Status |
| :--- | :---: | :---: |
| Target Instruments | `51` (`50` Nifty 50 equities + `NSE_INDEX\|Nifty 50`) | **Complete (`0` unavailable)** |
| Series Audited (`instrument × timeframe`) | `153` (`51 × 3`) | **Complete** |
| Zero-Bar Series | `0` | **`PASS`** |
| Total Bars Stored | **`5,862,182`** | **Verified real OHLCV** |
| Duplicate Timestamps (`duplicate_timestamps`) | `0` | **`PASS`** |
| Out-of-Order Bars (`out_of_order_bars`) | `0` | **`PASS`** |
| Missing Intra-Session Intervals (`missing_intervals`) | `0` | **`PASS`** |
| Suspicious Corporate-Action Jumps (`>= 18%`) | `0` | **`PASS`** |
| Synthetic Missing-Bar Fabrication | None (`0` fabricated bars) | **`PASS`** |

---

## 3. Notable Coverage Observations

1. **Nifty 50 Index (`NSE_INDEX|Nifty 50`):** Complete coverage across `243` trading sessions (`2025-12-05` through `2026-11-30`): `90,820` (`1m`), `18,164` (`5m`), and `6,055` (`15m`) bars. Connected directly to `MarketContextEngine` so `nifty_data_verified=True` whenever 5m index snapshots are warmed up (and explicitly `UNAVAILABLE` otherwise).
2. **Seeded 10 Stocks (`BHARTIARTL`, `HDFCBANK`, `ICICIBANK`, `INFY`, `ITC`, `LT`, `MARUTI`, `RELIANCE`, `SUNPHARMA`, `TCS`):** Seeded cleanly from the untouched Phase 6.1 database (`242` trading sessions starting `2025-12-08` through `2026-11-30`: `90,445` `1m`, `18,089` `5m`, `6,030` `15m` bars each).
3. **`HINDUNILVR` (`INE030A01027`):** `243` trading sessions with `90,775` (`1m`), `18,155` (`5m`), and `6,052` (`15m`) bars (`45` fewer `1m` bars across session history; missing bars were **not** backfilled with fabricated values).
4. **Remaining `39` Constituents:** `243` trading sessions (`2025-12-05` to `2026-11-30`) with `90,820` (`1m`), `18,164` (`5m`), and `6,055` (`15m`) bars each.

---

## 4. Survivorship Bias Disclosure (`CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT`)

> **WARNING:** This dataset uses the **current** 50 constituents of the Nifty 50 index as of `2026-12-01` applied retrospectively over the preceding 12 months. Historical index additions, deletions, and constituent replacements are **not** modeled because point-in-time historical Nifty 50 index membership data is not included in the Upstox instrument feed. Accordingly, all Phase 6.2 backtest reports carry the explicit label **`CURRENT_CONSTITUENTS_SURVIVORSHIP_BIAS_PRESENT`**, and long-only results on surviving large-cap leaders carry upward survivorship bias compared to real-time historical constituent sets.
