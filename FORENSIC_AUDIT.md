# Forensic Audit: Phase 6.1 Historical Strategy Validation

> **Date:** 2026-12-01  
> **Scope:** Independent audit of `reports/phase6_1_historical_validation.json`, `STRATEGY_VALIDATION.md`, `BACKTEST_METHODOLOGY.md`, `src/nse_assistant/backtest/simulator.py`, `validation.py`, `costs.py`, `src/nse_assistant/risk/sizing.py`, `engine.py`, and actual holdout trades in `data/nse_historical_12m.db`.  
> **Policy:** No strategy thresholds or historical results were modified.

---

## 1. Summary Scorecard (8 Forensic Checks)

| # | Audit Check | Verdict | Primary Finding |
| :-: | :--- | :---: | :--- |
| 1 | 1% risk-per-trade limit respected in realized losses | **`FAIL`** | Worst `trend_pullback` losses reached `-₹1,239.54` (`+24%` over `₹1,000` cap) because `simulator.py` omits charges/slippage from sizing. |
| 2 | Identical calendar boundaries across instruments & timeframes | **`PARTIAL`** | All 10 stocks share the exact same cutoff, but `chronological_split` cut mid-session at `2026-09-17T15:11:00+05:30` instead of a day boundary. |
| 3 | 5m and 15m candles introduce look-ahead bias | **`FAIL`** | **Confirmed bug:** `simulator.py` groups Upstox bars by start timestamp `ts_ist`, exposing `5m`/`15m` bars 4–14 minutes before they close. |
| 4 | Realistic prices after 5-second reaction delay | **`PARTIAL`** | Conservative 1m OHLCV delay + slippage/spread model; sub-minute tick path unobservable in 1m bars. |
| 5 | NSE charges, brokerage, slippage & spread accuracy | **`PASS`** | Verified against `costs.py`; ~`₹93/trade` total friction explains why high-frequency 1m/5m strategies bled. |
| 6 | Position sizing & capital consistent with ₹1,00,000 | **`PASS`** | Long-only cash cap respected (`avg ₹32k–₹37k`, zero leverage, no double allocation); fixed `₹1,000` risk does not shrink as equity falls. |
| 7 | Maximum drawdown & profit factor calculations | **`PASS`** | `compute_metrics` net PF and closed-trade max DD match raw trade logs (`0.004` PF on ORB is real due to charges turning small wins negative). |
| 8 | 10-stock sample & survivorship bias impact | **`FAIL`** | Only 10/50 stocks tested, `NSE_INDEX|Nifty 50` bars missing (`nifty_direction="UNAVAILABLE"`), and survivorship bias present. |

---

## 2. Detailed Evidence & Identified Bugs

### Check 1: 1% Risk-Per-Trade Limit — **`FAIL`**
* **Evidence (`task-625` actual `trend_pullback` holdout trades):**
  * `INFY` (`2026-10-05T10:11` $\rightarrow$ `10:41`): `qty=76`, `entry=1033.48`, `exit=1019.70`, `sl=1020.47`, `gross=-₹1,047.28`, `charges+friction=₹192.26`, **`net=-₹1,239.54`**.
  * `HDFCBANK` (`2026-10-05T09:56` $\rightarrow$ `10:07`): `qty=118`, **`net=-₹1,161.12`**.
  * `MARUTI` (`2026-10-28T09:56` $\rightarrow$ `10:02`): `qty=5`, **`net=-₹1,131.86`**.
* **Bug (`src/nse_assistant/backtest/simulator.py#L165-L169`):** `EventDrivenBacktester` computes `qty_by_risk = int(risk_budget // risk_per_share)` without subtracting estimated charges, exit slippage, and exit spread—unlike `PositionSizer.calculate_size()` (`src/nse_assistant/risk/sizing.py#L80-L90`), which *does* refine `qty` downward to include round-trip charges.

### Check 2: Chronological Split Boundaries — **`PARTIAL`**
* **Evidence (`src/nse_assistant/backtest/validation.py#L194-L208`, `task-625`):**
  * Holdout ranges: `1m` (`180,890` bars, `2026-09-17T15:11` $\rightarrow$ `2026-11-30T15:29`), `5m` (`36,170` bars, `15:15` $\rightarrow$ `15:25`), `15m` (`12,060` bars, `15:15` $\rightarrow$ `15:15`).
  * All 10 stocks have identical counts (`18,089` 1m, `3,617` 5m, `1,206` 15m), **but** splitting at `15:11 IST` cuts across the middle of a trading session (`15:10` 5m and `15:00` 15m bars sit in `val` while `15:11–15:14` 1m bars sit in `holdout`).

### Check 3: 5m & 15m Look-Ahead Bias — **`FAIL` (Critical Simulator Bug)**
* **Bug (`src/nse_assistant/backtest/simulator.py#L115-L120`, `#L189-L197`):**
  * Upstox `HistoryV3Api` labels each candle by its **start timestamp** (`10:10:00` = `10:10–10:15` 5m bar).
  * `EventDrivenBacktester` groups bars by `b.ts_ist` (`bars_by_ts[b.ts_ist].append(b)`).
  * **Observed in actual holdout trade:** `INFY` `trend_pullback` emitted a signal at **`2026-10-05T10:10:00+05:30`** and entered at **`2026-10-05T10:11:00+05:30`**—4 minutes *before* the `10:10` 5m candle actually closed at `10:15:00`! The same bug leaks `15m` candles up to 14 minutes early.
  * *(Note: Even WITH this unfair look-ahead advantage, all 5m/15m strategies still failed.)*

### Check 4: Reaction Delay & Realistic Fills — **`PARTIAL`**
* **Evidence (`simulator.py#L223-L253`):** Entry occurs on the next `1m` bar (`signal_ts + 1m`) with adverse drift `(5/60) * 0.5 * (high - open) + 0.05% slippage + 0.025% half-spread`. Exits use `STOP_LOSS_GAP` and conservative `STOP_LOSS_AMBIGUOUS`. Sub-minute 5s tick paths remain unobservable in 1m OHLCV.

### Check 5: Indian Charges, Slippage & Spread — **`PASS`**
* **Evidence (`src/nse_assistant/backtest/costs.py#L67-L115`):** Brokerage (`min(₹20, 0.1%)`), STT (`0.025%` sell), NSE txn (`0.00322%`), SEBI (`0.0001%`), IPFT (`0.0001%`), stamp duty (`0.003%` buy), GST (`18%`), and friction match manual calculations. On `ORB` (`618` trades, avg `₹32,074`), `~₹93.26/trade` total charges+friction (`₹57,632.29`) consumed gross profits.

### Check 6: Position Sizing & ₹1,00,000 Capital — **`PASS`**
* **Evidence (`simulator.py#L168-L185`):** `avg_capital_allocated` was `₹36,739.39` (`trend_pullback`) and `₹32,074.28` (`ORB`), bounded by `max_simultaneous_positions=3` and `available_capital`. Zero leverage and no double allocation. *(Minor note: `risk_budget` stays fixed at `1%` of `initial_capital` rather than scaling with current equity.)*

### Check 7: Max Drawdown & Profit Factor — **`PASS`**
* **Evidence (`src/nse_assistant/backtest/validation.py#L74-L103`):** Net Profit Factor (`sum(net_wins) / abs(sum(net_losses))`) and closed-trade max drawdown (`peak - equity`) are mathematically consistent (`ORB` `PF=0.004` because `₹57.6k` charges turned almost all small gross winners into net losers).

### Check 8: 10-Stock Sample, Missing Index & Survivorship Bias — **`FAIL`**
* **Evidence (`run_hist_validation.py`, `reports/phase6_1_historical_validation.json`):** Only 10/50 stocks were evaluated, `NSE_INDEX|Nifty 50` historical candles were not downloaded (`nifty_data_verified=False`), and current constituents carry survivorship bias.

---

## 3. Prioritized List of Fixes (Before Any Future Re-Validation)

1. **[P0 — Critical] Fix 5m/15m Look-Ahead Bias in `simulator.py`:** Index `bars_by_ts` by **bar completion time** (`ts_ist + timedelta(minutes=timeframe.minutes)`) for `AnalysisPipeline` signals, while keeping `1m` bar `ts_ist` for entry/exit execution.
2. **[P0 — Critical] Unify `simulator.py` Sizing with `PositionSizer` (`sizing.py`):** Reuse `PositionSizer` so round-trip charges/slippage are included in `risk_budget` (preventing `-₹1,239` losses on a `₹1,000` cap) and scale `risk_budget` with current equity.
3. **[P1 — High] Align `chronological_split()` to Trading-Day Boundaries:** Split on `date` (`09:15 IST`) boundaries rather than mid-session timestamps.
4. **[P1 — High] Download `NSE_INDEX|Nifty 50` + Full 50-Stock History:** Populate `NSE_INDEX|Nifty 50` in `nse_historical_12m.db` so `MarketContextEngine` runs with verified index regime data across all 50 stocks.
5. **[P2 — Medium] Re-evaluate Strategy Frequency vs. Cost Drag:** Overtrading 1m/5m setups (`304–618` trades in 2.5 months) incurs `₹30k–₹58k` in friction on `₹1,00,000`; future hypotheses must target higher per-trade expectancy or lower turnover.
