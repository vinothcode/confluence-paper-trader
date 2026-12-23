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
import yfinance as yf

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



YF_INDEX_TICKERS = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "FINNIFTY": "^CNXFINANCE",
    "MIDCPNIFTY": "^NSEMDCP50",
}


def yahoo_symbol(symbol: str) -> str:
    """Map NSE cash symbols to Yahoo Finance tickers."""
    value = str(symbol).strip().upper()
    if value in YF_INDEX_TICKERS:
        return YF_INDEX_TICKERS[value]
    return value if value.startswith("^") else f"{value}.NS"


def _clean_yahoo(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    if isinstance(frame.columns, pd.MultiIndex):
        frame.columns = frame.columns.get_level_values(0)
    frame = frame.rename(columns={c: str(c).lower() for c in frame.columns})
    wanted = [c for c in ["open", "high", "low", "close", "volume"] if c in frame.columns]
    frame = frame[wanted].copy()
    frame.index = pd.to_datetime(frame.index, errors="coerce")
    if frame.index.tz is None:
        frame.index = frame.index.tz_localize("Asia/Kolkata")
    else:
        frame.index = frame.index.tz_convert("Asia/Kolkata")
    for col in wanted:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    return frame.dropna(subset=["open", "high", "low", "close"]).sort_index()


@st.cache_data(ttl=900, show_spinner=False)
def yfinance_timeframes(symbol: str):
    """Fetch 1D and 1H from Yahoo; derive exchange-session-aligned 4H bars from 1H."""
    ticker = yahoo_symbol(symbol)
    daily_raw = yf.Ticker(ticker).history(period="5y", interval="1d",
        auto_adjust=False, actions=False, repair=True)
    hourly_raw = yf.Ticker(ticker).history(period="730d", interval="1h",
        auto_adjust=False, actions=False, repair=True)
    daily = _clean_yahoo(daily_raw)
    hourly = _clean_yahoo(hourly_raw)
    if hourly.empty:
        four_hour = hourly.copy()
    else:
        four_hour = hourly.resample("4h", origin="start_day", offset="9h15min",
            label="left", closed="left").agg({
                "open": "first", "high": "max", "low": "min",
                "close": "last", "volume": "sum"
            }).dropna(subset=["open", "high", "low", "close"])
        # Keep only bars beginning during the NSE regular session.
        four_hour = four_hour.between_time("09:15", "15:30")
    return daily, four_hour, hourly

def analyse_instrument(row):
    """Scan one NSE F&O underlying using Daily/4H zone overlap and 1H confirmation."""
    key=str(row["instrument_key"])
    from supply_demand_engine import analyse_supply_demand
    daily,four_hour,hourly=yfinance_timeframes(str(row["name"]))
    if min(len(daily),len(four_hour),len(hourly))<100:
        raise ValueError("Insufficient Yahoo Finance Daily/4H/1H history.")
    structure=analyse_supply_demand(daily,four_hour,hourly)
    if "error" in structure: raise ValueError(structure["error"])
    best=structure.get("best_setup")
    side=best["side"] if best else "NONE"
    entry=float(best["entry"]) if best else float(hourly.iloc[-2].close)
    stop=float(best["stop"]) if best else entry
    target=float(best["target"]) if best else entry
    return {
        "symbol":str(row["name"]),"instrument_key":key,"side":side,
        "entry":entry,"stop":stop,"target":target,
        "score":int(structure.get("confluence_score",0)),
        "trade_valid":bool(structure.get("trade_valid")),
        "entry_status":structure.get("entry_status","NO_OVERLAP"),
        "zone_type":best.get("type","None") if best else "None",
        "zone_low":float(best["low"]) if best else np.nan,
        "zone_high":float(best["high"]) if best else np.nan,
        "zone_fresh":bool(best["fresh"]) if best else False,
        "zone_overlap_strength":float(best["strength"]) if best else 0.0,
        "distance_to_zone_pct":float(best["distance_pct"]) if best else np.nan,
        "price_action_confirmed":bool(best and best["confirmation"] in ("BULLISH","BEARISH")),
        "daily_bars":len(daily),"4h_bars":len(four_hour),"1h_bars":len(hourly),
        "daily_last":str(daily.index[-1]),"4h_last":str(four_hour.index[-1]),
        "1h_last":str(hourly.index[-2]),
        "lot_size":max(int(row.get("lot_size") or 1),1),
        "expiry":str(row.get("expiry","")),
        "last_candle":str(hourly.index[-2]),
        "strategy":"Multi-timeframe Supply/Demand Overlap",
        "risk_reward":3.0 if best and best["trade_valid"] else np.nan,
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
