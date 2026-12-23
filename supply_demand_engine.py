"""Multi-timeframe supply/demand overlap strategy. No harmonic or indicator signals."""
from __future__ import annotations
import numpy as np
import pandas as pd

REQ={"open","high","low","close"}

def _atr(df, period=14):
    tr=pd.concat([df.high-df.low,(df.high-df.close.shift()).abs(),(df.low-df.close.shift()).abs()],axis=1).max(axis=1)
    return tr.rolling(period,min_periods=period).mean()

def detect_zones(frame, timeframe, lookback=180, base_max=4):
    if frame is None or frame.empty or not REQ.issubset(frame.columns): return []
    d=frame.copy()
    for c in REQ: d[c]=pd.to_numeric(d[c],errors="coerce")
    d=d.dropna(subset=list(REQ)).reset_index(drop=True)
    if len(d)<35: return []
    atr=_atr(d)
    zones=[]
    start=max(15,len(d)-lookback)
    for i in range(start,len(d)-1):
        av=atr.iloc[i]
        if not np.isfinite(av) or av<=0: continue
        for n in range(1,base_max+1):
            base=d.iloc[i-n:i]
            lo=float(base.low.min()); hi=float(base.high.max())
            if hi-lo>1.25*float(av): continue
            impulse=d.iloc[i]
            body=abs(float(impulse.close-impulse.open))
            if body<1.25*float(av): continue
            if float(impulse.close)>hi and float(impulse.close)>float(impulse.open): typ="DEMAND"
            elif float(impulse.close)<lo and float(impulse.close)<float(impulse.open): typ="SUPPLY"
            else: continue
            later=d.iloc[i+1:]
            tested=bool(((later.low<=hi)&(later.high>=lo)).any())
            zones.append({"type":typ,"low":lo,"high":hi,"timeframe":timeframe,
                "formed_at":str(frame.index[min(i,len(frame.index)-1)]),"fresh":not tested,
                "tested":tested,"impulse_atr":round(body/float(av),2)})
            break
    return zones[-40:]

def _overlap(a,b):
    lo=max(float(a["low"]),float(b["low"])); hi=min(float(a["high"]),float(b["high"]))
    return (lo,hi) if hi>lo else None

def _zone_overlaps(daily, four_hour):
    out=[]
    for a in daily:
        for b in four_hour:
            if a["type"]!=b["type"]: continue
            ov=_overlap(a,b)
            if not ov: continue
            lo,hi=ov
            out.append({"type":a["type"],"low":lo,"high":hi,
                "timeframes":["1D","4H"],"daily_zone":a,"four_hour_zone":b,
                "fresh":bool(a["fresh"] and b["fresh"]),
                "strength":round(min(100,45+min(a["impulse_atr"],3)*8+min(b["impulse_atr"],3)*8+(12 if a["fresh"] and b["fresh"] else 0)),1)})
    # Prefer the narrowest, freshest overlap; retain distinct price bands.
    out.sort(key=lambda z:(z["fresh"],z["strength"]),reverse=True)
    kept=[]
    for z in out:
        if not any(_overlap(z,k) and z["type"]==k["type"] for k in kept): kept.append(z)
    return kept[:30]

def _one_hour_rejection(hourly, zone):
    if hourly is None or len(hourly)<2: return None
    # Use the most recent completed 1H candle, not an in-progress bar.
    x=hourly.iloc[-2]
    intersects=float(x.low)<=zone["high"] and float(x.high)>=zone["low"]
    if not intersects: return None
    if zone["type"]=="DEMAND" and float(x.close)>float(x.open) and float(x.close)>zone["low"]:
        return "BULLISH"
    if zone["type"]=="SUPPLY" and float(x.close)<float(x.open) and float(x.close)<zone["high"]:
        return "BEARISH"
    return None

def analyse_supply_demand(daily, four_hour, hourly):
    frames=[daily,four_hour,hourly]
    for f in frames:
        if f is None or f.empty or not REQ.issubset(f.columns):
            return {"error":"Daily, 4H and 1H OHLC history are all required."}
    if len(daily)<35 or len(four_hour)<35 or len(hourly)<35:
        return {"error":"Insufficient history: at least 35 candles per timeframe are required."}
    dz=detect_zones(daily,"1D"); hz=detect_zones(four_hour,"4H"); one_z=detect_zones(hourly,"1H")
    overlaps=_zone_overlaps(dz,hz)
    last=float(hourly.iloc[-2].close)
    setups=[]
    atr=float(_atr(daily).iloc[-1])
    if not np.isfinite(atr) or atr<=0: atr=max(last*0.01,0.01)
    for z in overlaps:
        center=(z["low"]+z["high"])/2
        dist=abs(last-center)/max(last,1e-9)*100
        confirmation=_one_hour_rejection(hourly,z)
        side="LONG" if z["type"]=="DEMAND" else "SHORT"
        entry=last
        buffer=max(atr*0.12,entry*0.001)
        stop=z["low"]-buffer if side=="LONG" else z["high"]+buffer
        risk=entry-stop if side=="LONG" else stop-entry
        target=entry+3*risk if side=="LONG" else entry-3*risk
        touched=last>=z["low"] and last<=z["high"]
        valid=bool(confirmation and dist<=2.0 and risk>0 and target>0)
        setups.append({**z,"side":side,"entry":entry,"stop":stop,"target":target,
            "risk_reward":3.0 if valid else np.nan,"distance_pct":round(dist,2),
            "zone_touched":bool(touched),"confirmation":confirmation or "PENDING",
            "trade_valid":valid,"status":"CONFIRMED" if valid else "WATCH"})
    setups.sort(key=lambda z:(z["trade_valid"],z["strength"],z["fresh"]),reverse=True)
    best=setups[0] if setups else None
    return {"direction":("BULLISH" if best and best["type"]=="DEMAND" else "BEARISH" if best else "NEUTRAL"),
        "daily_zones":dz,"four_hour_zones":hz,"one_hour_zones":one_z,
        "overlaps":overlaps,"setups":setups,"best_setup":best,
        "trade_valid":bool(best and best["trade_valid"]),
        "entry_status":best["status"] if best else "NO_OVERLAP",
        "confluence_score":int(best["strength"]) if best else 0,
        "note":"Only overlapping Daily and 4H supply/demand zones qualify. Entry requires rejection by the latest completed 1H candle. No harmonic patterns or other indicator filters are used."}
