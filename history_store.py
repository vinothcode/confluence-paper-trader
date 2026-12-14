"""Persistent OHLCV history cache with incremental Upstox V3 refreshes."""
from __future__ import annotations
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote
import pandas as pd
import requests
from scanner_engine import headers

DB_PATH = Path(__file__).resolve().parent / "data" / "market_history.sqlite"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

def _connect():
    c=sqlite3.connect(DB_PATH, timeout=30)
    c.execute("""CREATE TABLE IF NOT EXISTS candles (
        instrument_key TEXT NOT NULL, timeframe TEXT NOT NULL, timestamp TEXT NOT NULL,
        open REAL, high REAL, low REAL, close REAL, volume REAL, oi REAL,
        PRIMARY KEY(instrument_key,timeframe,timestamp))""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_candles_key_tf ON candles(instrument_key,timeframe,timestamp)")
    return c

def _request_v3(instrument_key: str, unit: str, interval: int, start: date, end: date) -> pd.DataFrame:
    url=f"https://api.upstox.com/v3/historical-candle/{quote(instrument_key,safe='')}/{unit}/{interval}/{end.isoformat()}/{start.isoformat()}"
    response=requests.get(url,headers=headers(),timeout=30)
    response.raise_for_status()
    body=response.json()
    if body.get("status")!="success":
        raise RuntimeError(str(body))
    rows=body.get("data",{}).get("candles",[])
    if not rows:
        return pd.DataFrame(columns=["timestamp","open","high","low","close","volume","oi"])
    f=pd.DataFrame(rows,columns=["timestamp","open","high","low","close","volume","oi"])
    f["timestamp"]=pd.to_datetime(f["timestamp"],errors="coerce")
    for col in ["open","high","low","close","volume","oi"]:
        f[col]=pd.to_numeric(f[col],errors="coerce")
    return f.dropna(subset=["timestamp","close"])

def _save(key: str, timeframe: str, frame: pd.DataFrame):
    if frame.empty:return
    rows=[]
    for r in frame.itertuples(index=False):
        rows.append((key,timeframe,pd.Timestamp(r.timestamp).isoformat(),float(r.open),float(r.high),
                     float(r.low),float(r.close),float(r.volume or 0),float(r.oi or 0)))
    with _connect() as c:
        c.executemany("""INSERT INTO candles VALUES(?,?,?,?,?,?,?,?,?)
          ON CONFLICT(instrument_key,timeframe,timestamp) DO UPDATE SET
          open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,
          volume=excluded.volume,oi=excluded.oi""",rows)

def load_history(instrument_key: str, timeframe: str="1day", years: int=3, refresh: bool=True) -> pd.DataFrame:
    """Return cached three-year daily history; fetch initial range and append latest data."""
    if timeframe not in {"1day","30minute"}:
        raise ValueError("Supported cached timeframes: 1day and 30minute.")
    unit,interval=("days",1) if timeframe=="1day" else ("minutes",30)
    today=date.today()
    with _connect() as c:
        row=c.execute("SELECT MAX(timestamp) FROM candles WHERE instrument_key=? AND timeframe=?",(instrument_key,timeframe)).fetchone()
    last=pd.to_datetime(row[0]) if row and row[0] else None
    if last is None:
        start=today-timedelta(days=365*years)
    else:
        start=(last.date()+timedelta(days=1)) if timeframe=="1day" else max(last.date()-timedelta(days=1),today-timedelta(days=90))
    if refresh and start<=today:
        # V3 allows up to one decade per daily request and one quarter per intraday request.
        cursor=start
        while cursor<=today:
            chunk_end=min(today,cursor+timedelta(days=3650 if timeframe=="1day" else 85))
            fresh=_request_v3(instrument_key,unit,interval,cursor,chunk_end)
            _save(instrument_key,timeframe,fresh)
            cursor=chunk_end+timedelta(days=1)
    with _connect() as c:
        frame=pd.read_sql_query("""SELECT timestamp,open,high,low,close,volume,oi FROM candles
          WHERE instrument_key=? AND timeframe=? ORDER BY timestamp""",c,params=(instrument_key,timeframe))
    if not frame.empty:
        frame["timestamp"]=pd.to_datetime(frame["timestamp"],errors="coerce")
        frame=frame.dropna(subset=["timestamp","close"]).reset_index(drop=True)
    return frame

def history_status(instrument_key: str, timeframe: str="1day") -> dict:
    with _connect() as c:
        row=c.execute("SELECT COUNT(*),MIN(timestamp),MAX(timestamp) FROM candles WHERE instrument_key=? AND timeframe=?",
                      (instrument_key,timeframe)).fetchone()
    return {"bars":int(row[0] or 0),"first":row[1],"last":row[2]}
