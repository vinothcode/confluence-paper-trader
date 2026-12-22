from __future__ import annotations

import gzip
import io
import os
from datetime import date, timedelta
from urllib.parse import quote

import pandas as pd
import numpy as np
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
    """Scan one NSE F&O underlying with Harmonic PRZ + supply/demand only."""
    key = str(row["instrument_key"])
    from history_store import load_history
    from confluence_engine import analyse_confluence

    daily = load_history(key, "1day", years=3, refresh=True)
    thirty = candles(key, "30minute")
    one = candles(key, "1minute", intraday=True)
    if min(len(daily), len(thirty), len(one)) < 100:
        raise ValueError("Insufficient daily, 30-minute or current-session 1-minute candles.")

    five = one.set_index("timestamp").resample("5min").agg(
        {"open":"first","high":"max","low":"min","close":"last","volume":"sum"}
    ).dropna()
    if len(five) < 2:
        raise ValueError("Insufficient completed 5-minute candles for entry confirmation.")

    structure = analyse_confluence(daily, entry_frame=five)
    best = structure.get("best_setup")
    last = five.iloc[-1]
    entry = float(last.close)
    atr_frame = pd.concat([
        daily.high-daily.low,
        (daily.high-daily.close.shift()).abs(),
        (daily.low-daily.close.shift()).abs()
    ], axis=1).max(axis=1)
    atr = float(atr_frame.rolling(14).mean().iloc[-1])
    if not np.isfinite(atr) or atr <= 0:
        raise ValueError("Daily ATR unavailable.")

    side = "LONG" if structure.get("direction") == "BULLISH" else "SHORT" if structure.get("direction") == "BEARISH" else "NONE"
    trade_valid = bool(structure.get("trade_valid"))
    score = int(structure.get("confluence_score", 0))
    if best:
        buffer = max(atr * 0.15, entry * 0.001)
        if side == "LONG":
            stop = min(float(best["zone_low"]), float(best["prz_low"])) - buffer
            risk = entry - stop
            target = entry + 3.0 * risk if risk > 0 else entry
        elif side == "SHORT":
            stop = max(float(best["zone_high"]), float(best["prz_high"])) + buffer
            risk = stop - entry
            target = entry - 3.0 * risk if risk > 0 else entry
        else:
            stop = target = entry
        if risk <= 0 or (side == "SHORT" and target <= 0):
            trade_valid = False
    else:
        stop = target = entry
        risk = 0.0
        trade_valid = False

    return {
        "symbol": str(row["name"]), "instrument_key": key, "side": side,
        "entry": entry, "stop": float(stop), "target": float(target), "atr": atr,
        "score": score, "trade_valid": trade_valid,
        "entry_status": structure.get("entry_status", "NO_CONFLUENCE"),
        "pattern": best.get("pattern", "None") if best else "None",
        "prz_low": float(best["prz_low"]) if best else np.nan,
        "prz_high": float(best["prz_high"]) if best else np.nan,
        "zone_type": best.get("zone_type", "None") if best else "None",
        "zone_low": float(best["zone_low"]) if best else np.nan,
        "zone_high": float(best["zone_high"]) if best else np.nan,
        "zone_fresh": bool(best["zone_fresh"]) if best else False,
        "prz_zone_overlap_pct": float(best["overlap_pct"]) if best else 0.0,
        "distance_to_prz_pct": float(best["distance_pct"]) if best else np.nan,
        "price_action_confirmed": bool(best["price_action_confirmed"]) if best else False,
        "daily_bars": len(daily), "5m_bars": len(five),
        "lot_size": max(int(row.get("lot_size") or 1), 1),
        "expiry": str(row.get("expiry", "")),
        "last_candle": str(five.index[-1]),
        "strategy": "Harmonic PRZ + Supply/Demand",
        "risk_reward": 3.0 if trade_valid else np.nan,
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
