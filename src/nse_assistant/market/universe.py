"""Nifty 50 constituent retrieval and Upstox NSE_EQ instrument key resolution."""

import gzip
import json
from pathlib import Path

import httpx

from nse_assistant.models import InstrumentInfo

UPSTOX_NSE_INSTRUMENTS_URL = (
    "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
)
NSE_NIFTY50_API_URL = "https://www.nseindia.com/api/equity-stockIndices?index=NIFTY%2050"

# Offline/fallback Nifty 50 reference universe (50 symbols with ISIN-based NSE_EQ keys & sectors).
# Live sync via `sync_nifty50_universe()` refreshes constituents & keys from NSE + Upstox master.
FALLBACK_NIFTY50: list[tuple[str, str, str]] = [
    ("ADANIENT", "INE423A01024", "METALS"),
    ("ADANIPORTS", "INE742F01042", "INFRA"),
    ("APOLLOHOSP", "INE437A01024", "HEALTHCARE"),
    ("ASIANPAINT", "INE021A01026", "CONSUMER"),
    ("AXISBANK", "INE238A01034", "BANKING"),
    ("BAJAJ-AUTO", "INE917I01010", "AUTO"),
    ("BAJFINANCE", "INE296A01024", "FINANCE"),
    ("BAJAJFINSV", "INE918I01026", "FINANCE"),
    ("BEL", "INE263A01024", "DEFENCE"),
    ("BHARTIARTL", "INE397D01024", "TELECOM"),
    ("BPCL", "INE029A01011", "ENERGY"),
    ("BRITANNIA", "INE216A01030", "FMCG"),
    ("CIPLA", "INE059A01026", "PHARMA"),
    ("COALINDIA", "INE522F01014", "ENERGY"),
    ("DRREDDY", "INE089A01031", "PHARMA"),
    ("EICHERMOT", "INE066A01021", "AUTO"),
    ("GRASIM", "INE047A01021", "MATERIALS"),
    ("HCLTECH", "INE860A01027", "IT"),
    ("HDFCBANK", "INE040A01034", "BANKING"),
    ("HDFCLIFE", "INE795G01014", "INSURANCE"),
    ("HEROMOTOCO", "INE158A01026", "AUTO"),
    ("HINDALCO", "INE038A01020", "METALS"),
    ("HINDUNILVR", "INE030A01027", "FMCG"),
    ("ICICIBANK", "INE090A01021", "BANKING"),
    ("INDUSINDBK", "INE095A01012", "BANKING"),
    ("INFY", "INE009A01021", "IT"),
    ("ITC", "INE154A01025", "FMCG"),
    ("JSWSTEEL", "INE019A01038", "METALS"),
    ("KOTAKBANK", "INE237A01028", "BANKING"),
    ("LT", "INE018A01030", "INFRA"),
    ("M&M", "INE101A01026", "AUTO"),
    ("MARUTI", "INE585B01010", "AUTO"),
    ("NESTLEIND", "INE239A01024", "FMCG"),
    ("NTPC", "INE733E01010", "POWER"),
    ("ONGC", "INE213A01029", "ENERGY"),
    ("POWERGRID", "INE752E01010", "POWER"),
    ("RELIANCE", "INE002A01018", "ENERGY"),
    ("SBILIFE", "INE123W01016", "INSURANCE"),
    ("SBIN", "INE062A01020", "BANKING"),
    ("SHRIRAMFIN", "INE721A01013", "FINANCE"),
    ("SUNPHARMA", "INE044A01036", "PHARMA"),
    ("TATACONSUM", "INE192A01025", "FMCG"),
    ("TMPV", "INE155A01022", "AUTO"),
    ("TATASTEEL", "INE081A01020", "METALS"),
    ("TCS", "INE467B01029", "IT"),
    ("TECHM", "INE669C01036", "IT"),
    ("TITAN", "INE280A01028", "CONSUMER"),
    ("TRENT", "INE849A01020", "CONSUMER"),
    ("ULTRACEMCO", "INE481G01011", "MATERIALS"),
    ("WIPRO", "INE075A01022", "IT"),
]


def default_fallback_universe() -> list[InstrumentInfo]:
    """Return deterministic 50-stock Nifty 50 list for offline/replay use."""
    return [
        InstrumentInfo(
            symbol=sym,
            name=sym,
            isin=isin,
            instrument_key=f"NSE_EQ|{isin}",
            sector=sector,
            exchange="NSE_EQ",
        )
        for sym, isin, sector in FALLBACK_NIFTY50
    ]


def fetch_upstox_nse_instruments(timeout: float = 30.0) -> dict[str, dict]:
    """Download and index Upstox NSE_EQ equity master by trading_symbol."""
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(UPSTOX_NSE_INSTRUMENTS_URL)
        resp.raise_for_status()
        raw = gzip.decompress(resp.content)
        records = json.loads(raw.decode("utf-8"))
    by_symbol: dict[str, dict] = {}
    for rec in records:
        if rec.get("segment") == "NSE_EQ" and rec.get("instrument_type") == "EQ":
            sym = str(rec.get("trading_symbol", "")).upper().strip()
            if sym:
                by_symbol[sym] = rec
    return by_symbol


def fetch_nifty50_symbols(timeout: float = 15.0) -> list[str]:
    """Fetch current Nifty 50 constituent symbols from NSE India."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json",
        "Referer": "https://www.nseindia.com/",
    }
    with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
        client.get("https://www.nseindia.com")
        resp = client.get(NSE_NIFTY50_API_URL)
        resp.raise_for_status()
        payload = resp.json()
    symbols = [
        str(row["symbol"]).upper().strip()
        for row in payload.get("data", [])
        if row.get("symbol") and row.get("symbol") != "NIFTY 50"
    ]
    return symbols[:50]


def load_or_sync_universe(
    cache_path: Path, force_sync: bool = False
) -> tuple[list[InstrumentInfo], str]:
    """Load cached Nifty 50 universe or sync live from NSE + Upstox master.

    Returns (instruments, source_label) where source_label is 'live', 'cache', or 'fallback'.
    """
    if not force_sync and cache_path.exists():
        try:
            raw = json.loads(cache_path.read_text(encoding="utf-8"))
            items = [InstrumentInfo.model_validate(item) for item in raw]
            if len(items) == 50:
                return items, "cache"
        except Exception:
            pass

    if force_sync:
        sector_map = {sym: sec for sym, _, sec in FALLBACK_NIFTY50}
        upstox_map = fetch_upstox_nse_instruments()
        try:
            symbols = fetch_nifty50_symbols()
        except Exception:
            symbols = [sym for sym, _, _ in FALLBACK_NIFTY50]

        resolved: list[InstrumentInfo] = []
        for sym in symbols:
            rec = upstox_map.get(sym)
            if rec:
                resolved.append(
                    InstrumentInfo(
                        symbol=sym,
                        name=str(rec.get("name", sym)),
                        isin=str(rec.get("isin", "")),
                        instrument_key=str(rec["instrument_key"]),
                        sector=sector_map.get(sym, "UNKNOWN"),
                        exchange="NSE_EQ",
                    )
                )
        if len(resolved) == 50:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps([i.model_dump() for i in resolved], indent=2),
                encoding="utf-8",
            )
            return resolved, "live"

    return default_fallback_universe(), "fallback"
