from __future__ import annotations

import gzip
import io
import os
from datetime import date, timedelta
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

BASE = "https://api.upstox.com"


def token_value():
    token = os.getenv("UPSTOX_ACCESS_TOKEN", "")
    try:
        token = st.secrets.get("UPSTOX_ACCESS_TOKEN", token) or token
    except Exception:
        pass
    return token


def headers():
    token = token_value()
    if not token:
        raise RuntimeError("UPSTOX_ACCESS_TOKEN is not configured in Streamlit Secrets or .env.")
    return {"Authorization": f"Bearer {token}", "Accept": "application/json"}


@st.cache_data(ttl=86400, show_spinner=False)
def instrument_master():
    url = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
    response = requests.get(url, timeout=60)
    response.raise_for_status()
    raw = gzip.decompress(response.content)
    records = pd.read_json(io.BytesIO(raw))
    if records.empty:
        raise RuntimeError("Upstox instrument master returned no instruments.")
    return records


def fno_universe():
    master = instrument_master()
    required = {"segment", "instrument_type", "instrument_key", "name"}
    if not required.issubset(master.columns):
        raise RuntimeError("Instrument master schema is missing required columns: " + ", ".join(sorted(required - set(master.columns))))
    futures = master[(master["segment"].astype(str) == "NSE_FO") & (master["instrument_type"].astype(str).str.upper().isin(["FUT", "FUTIDX", "FUTSTK"]))]
    if futures.empty:
        # Upstox instrument master versions may use FUT as the common instrument type.
        futures = master[(master["segment"].astype(str) == "NSE_FO") & master["instrument_type"].astype(str).str.upper().str.startswith("FUT")]
    futures = futures.copy()
    futures["expiry"] = pd.to_datetime(futures.get("expiry"), errors="coerce")
    futures = futures[futures["expiry"].isna() | (futures["expiry"].dt.date >= date.today())]
    futures = futures.sort_values("expiry").drop_duplicates("name", keep="first")
    cols = [c for c in ["name", "trading_symbol", "instrument_key", "underlying_key", "lot_size", "expiry", "instrument_type"] if c in futures.columns]
    return futures[cols].reset_index(drop=True)


@st.cache_data(ttl=240, show_spinner=False)
def candles(instrument_key: str, interval: str, intraday: bool = False):
    encoded = quote(instrument_key, safe="")
    if intraday:
        url = f"{BASE}/v2/historical-candle/intraday/{encoded}/{interval}"
    else:
        end = date.today()
        start = end - timedelta(days=365 if interval == "day" else 30)
        url = f"{BASE}/v2/historical-candle/{encoded}/{interval}/{end.isoformat()}/{start.isoformat()}"
    response = requests.get(url, headers=headers(), timeout=20)
    response.raise_for_status()
    body = response.json()
    if body.get("status") != "success":
        raise RuntimeError(str(body))
    rows = body.get("data", {}).get("candles", [])
    if not rows:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume", "oi"])
    frame = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume", "oi"])
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
    for col in ["open", "high", "low", "close", "volume", "oi"]:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    return frame.dropna(subset=["timestamp", "close"]).sort_values("timestamp").reset_index(drop=True)


def ema(series, period):
    return series.ewm(span=period, adjust=False).mean()


def analyse_instrument(row):
    key = str(row["instrument_key"])
    # Three-year daily structure is cached locally and refreshed incrementally.
    from history_store import load_history
    from confluence_engine import analyse_confluence
    daily = load_history(key, "1day", years=3, refresh=True)
    thirty = candles(key, "30minute")
    one = candles(key, "1minute", intraday=True)
    if min(len(daily), len(thirty), len(one)) < 30:
        raise ValueError("Insufficient daily, 30-minute or current-session 1-minute candles.")
    daily_bias = "BULLISH" if ema(daily.close, 20).iloc[-1] > ema(daily.close, 50).iloc[-1] else "BEARISH"
    thirty_bias = "BULLISH" if ema(thirty.close, 20).iloc[-1] > ema(thirty.close, 50).iloc[-1] else "BEARISH"
    five = one.set_index("timestamp").resample("5min").agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna()
    fifteen = one.set_index("timestamp").resample("15min").agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna()
    hourly = thirty.set_index("timestamp").resample("1h").agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna()
    if min(len(five), len(fifteen), len(hourly)) < 20:
        raise ValueError("Insufficient intraday history for 5m/15m/1h alignment.")
    five_bias = "BULLISH" if ema(five.close, 9).iloc[-1] > ema(five.close, 21).iloc[-1] else "BEARISH"
    fifteen_bias = "BULLISH" if ema(fifteen.close, 9).iloc[-1] > ema(fifteen.close, 21).iloc[-1] else "BEARISH"
    hourly_bias = "BULLISH" if ema(hourly.close, 9).iloc[-1] > ema(hourly.close, 21).iloc[-1] else "BEARISH"
    last = five.iloc[-1]
    previous = five.iloc[-21:-1]
    tr = pd.concat([(daily.high-daily.low), (daily.high-daily.close.shift()).abs(), (daily.low-daily.close.shift()).abs()], axis=1).max(axis=1)
    atr = float(tr.rolling(14).mean().iloc[-1])
    if not atr or pd.isna(atr) or atr <= 0:
        raise ValueError("ATR unavailable.")
    structure = analyse_confluence(daily)
    side = "LONG" if five_bias == "BULLISH" else "SHORT"
    if structure.get("direction") == "BULLISH":
        side = "LONG"
    elif structure.get("direction") == "BEARISH":
        side = "SHORT"
    aligned = [daily_bias, thirty_bias, hourly_bias, fifteen_bias, five_bias]
    same = sum(x == side for x in aligned)
    breakout = float(last.close) > float(previous.high.max()) if side == "LONG" else float(last.close) < float(previous.low.min())
    score = 35 + same * 5 + (8 if breakout else 0)
    score += int(structure.get("confluence_score", 0) * 0.25)
    score = min(score, 98)
    entry = float(last.close)
    stop = entry - 1.5*atr if side == "LONG" else entry + 1.5*atr
    target = entry + 3*atr if side == "LONG" else entry - 3*atr
    lot = int(row.get("lot_size") or 1)
    return {
        "symbol": str(row["name"]), "instrument_key": key, "side": side, "entry": entry,
        "stop": stop, "target": target, "atr": atr, "score": min(score, 98),
        "daily": daily_bias, "4h": thirty_bias, "1h": hourly_bias,
        "15m": fifteen_bias, "5m": five_bias, "breakout": bool(breakout),
        "lot_size": max(lot, 1), "expiry": str(row.get("expiry", "")),
        "last_candle": str(last.name),
        "structure_direction": structure.get("direction", "NEUTRAL"),
        "smc_bos": structure.get("bos", "NONE"),
        "liquidity_sweep": structure.get("liquidity_sweep", "NONE"),
        "elliott_context": structure.get("elliott_context", "UNCLEAR"),
        "harmonic_patterns": ", ".join(p.get("pattern", "") for p in structure.get("harmonic_patterns", [])) or "None",
        "demand_zone": (f'{structure["nearest_demand"]["low"]:.2f}-{structure["nearest_demand"]["high"]:.2f}' if structure.get("nearest_demand") else "None"),
        "supply_zone": (f'{structure["nearest_supply"]["low"]:.2f}-{structure["nearest_supply"]["high"]:.2f}' if structure.get("nearest_supply") else "None"),
        "structure_score": int(structure.get("confluence_score", 0)),
    }


def scan_universe(progress=None):
    universe = fno_universe()
    results, errors = [], []
    total = len(universe)
    for idx, row in universe.iterrows():
        try:
            results.append(analyse_instrument(row))
        except Exception as exc:
            errors.append({"symbol": str(row.get("name", "Unknown")), "reason": str(exc)[:220]})
        if progress:
            progress((idx + 1) / max(total, 1), idx + 1, total)
    return pd.DataFrame(results), pd.DataFrame(errors), total
