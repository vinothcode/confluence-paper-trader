"""Rule-based market-structure confluence: supply/demand, SMC, harmonic and Elliott heuristics."""
from __future__ import annotations
import numpy as np
import pandas as pd

def _pivots(df: pd.DataFrame, left: int=3, right: int=3):
    h=df["high"].to_numpy(float); l=df["low"].to_numpy(float); out=[]
    for i in range(left,len(df)-right):
        if h[i]>=max(h[i-left:i+right+1]) and h[i]>max(h[i-left:i] if i>left else [-np.inf]):
            out.append((i,"H",h[i]))
        if l[i]<=min(l[i-left:i+right+1]) and l[i]<min(l[i-left:i] if i>left else [np.inf]):
            out.append((i,"L",l[i]))
    return sorted(out)

def _zones(df: pd.DataFrame, pivots, atr: float):
    zones=[]
    for i,kind,price in pivots:
        row=df.iloc[i]
        # Demand/supply base is the pivot candle's full wick/body range.
        lo=float(min(row.low,row.open,row.close)); hi=float(max(row.high,row.open,row.close))
        if hi-lo>max(atr*1.5,price*.025): continue
        zones.append({"type":"DEMAND" if kind=="L" else "SUPPLY","low":lo,"high":hi,
                      "formed_at":str(row.timestamp),"pivot_index":i,"tested":False})
    # Keep most recent distinct zones and flag retests after formation.
    compact=[]
    for z in zones:
        overlap=next((q for q in compact if q["type"]==z["type"] and min(q["high"],z["high"])>=max(q["low"],z["low"])),None)
        if overlap: compact.remove(overlap)
        compact.append(z)
    for z in compact:
        later=df.iloc[z["pivot_index"]+1:]
        z["tested"]=bool(((later.low<=z["high"])&(later.high>=z["low"])).any())
        z["fresh"]=not z["tested"]
    return compact[-12:]

def _harmonics(pivots, tolerance=.12):
    # Ratios are approximate pattern filters, not a discretionary Elliott/harmonic count.
    if len(pivots)<5:return []
    p=pivots[-5:]; vals=[x[2] for x in p]
    X,A,B,C,D=vals
    xa=abs(A-X); ab=abs(B-A); bc=abs(C-B); cd=abs(D-C)
    if min(xa,ab,bc,cd)<=0:return []
    r_ab=ab/xa; r_bc=bc/ab; r_cd=cd/bc; r_ad=abs(D-A)/xa
    checks={
      "Gartley":(.618,.786,1.272, .786),
      "Bat":(.50,.886,1.618,.886),
      "Butterfly":(.786,.886,1.618,1.27),
      "Crab":(.50,.886,2.618,1.618),
    }
    found=[]
    for name,(ab0,bc0,cd0,ad0) in checks.items():
        # XAB, ABC and BCD ratios; AD retracement/extension.
        score=np.mean([abs(r_ab-ab0)/ab0,abs(r_bc-bc0)/bc0,abs(r_cd-cd0)/cd0,abs(r_ad-ad0)/ad0])
        if score<=tolerance:
            found.append({"pattern":name,"direction":"BULLISH" if p[-1][1]=="L" else "BEARISH",
                          "ratio_error":round(float(score),3),"completion_price":float(D)})
    return found

def analyse_confluence(frame: pd.DataFrame) -> dict:
    required={"timestamp","open","high","low","close"}
    if frame.empty or not required.issubset(frame.columns):
        return {"error":"OHLCV frame is empty or missing required columns."}
    d=frame.copy().reset_index(drop=True)
    for c in ["open","high","low","close"]:
        d[c]=pd.to_numeric(d[c],errors="coerce")
    d=d.dropna(subset=["open","high","low","close"]).reset_index(drop=True)
    if len(d)<80:return {"error":f"Need at least 80 candles; found {len(d)}."}
    tr=pd.concat([d.high-d.low,(d.high-d.close.shift()).abs(),(d.low-d.close.shift()).abs()],axis=1).max(axis=1)
    atr=float(tr.rolling(14).mean().iloc[-1])
    piv=_pivots(d,3,3)
    zones=_zones(d,piv,atr)
    last=float(d.close.iloc[-1]); recent=piv[-8:]
    highs=[p[2] for p in recent if p[1]=="H"]; lows=[p[2] for p in recent if p[1]=="L"]
    prior_high=max(highs[:-1]) if len(highs)>1 else None
    prior_low=min(lows[:-1]) if len(lows)>1 else None
    bos="BULLISH" if prior_high and last>prior_high else "BEARISH" if prior_low and last<prior_low else "NONE"
    # Liquidity sweep: wick pierces a prior pivot then closes back across it.
    candle=d.iloc[-1]
    sweep="BULLISH" if prior_low and candle.low<prior_low and candle.close>prior_low else "BEARISH" if prior_high and candle.high>prior_high and candle.close<prior_high else "NONE"
    demand=[z for z in zones if z["type"]=="DEMAND" and z["low"]<=last<=z["high"]]
    supply=[z for z in zones if z["type"]=="SUPPLY" and z["low"]<=last<=z["high"]]
    nearest_d=max((z for z in zones if z["type"]=="DEMAND" and z["high"]<last),key=lambda z:z["high"],default=None)
    nearest_s=min((z for z in zones if z["type"]=="SUPPLY" and z["low"]>last),key=lambda z:z["low"],default=None)
    # Simplified swing-sequence Elliott context: wave-like impulse structure, not a formal wave count.
    seq=[p[1] for p in recent]
    elliott="UP_SWING_SEQUENCE" if len(seq)>=4 and seq[-4:]==["L","H","L","H"] and len(highs)>=2 and len(lows)>=2 and highs[-1]>highs[-2] and lows[-1]>lows[-2] else "DOWN_SWING_SEQUENCE" if len(seq)>=4 and seq[-4:]==["H","L","H","L"] and len(highs)>=2 and len(lows)>=2 and highs[-1]<highs[-2] and lows[-1]<lows[-2] else "UNCLEAR"
    harmonics=_harmonics(piv)
    near_d=bool(demand) or bool(nearest_d and last-nearest_d["high"]<=atr*.5)
    near_s=bool(supply) or bool(nearest_s and nearest_s["low"]-last<=atr*.5)
    direction="BULLISH" if near_d and (sweep=="BULLISH" or bos=="BULLISH" or elliott=="UP_SWING_SEQUENCE") else "BEARISH" if near_s and (sweep=="BEARISH" or bos=="BEARISH" or elliott=="DOWN_SWING_SEQUENCE") else "NEUTRAL"
    score=0
    score+=35 if near_d or near_s else 0
    score+=20 if bos!="NONE" else 0
    score+=20 if sweep!="NONE" else 0
    score+=15 if elliott!="UNCLEAR" else 0
    score+=10 if harmonics else 0
    return {"direction":direction,"confluence_score":score,"bos":bos,"liquidity_sweep":sweep,
            "elliott_context":elliott,"harmonic_patterns":harmonics,"supply_zones":[z for z in zones if z["type"]=="SUPPLY"],
            "demand_zones":[z for z in zones if z["type"]=="DEMAND"],"active_demand":demand,
            "active_supply":supply,"nearest_demand":nearest_d,"nearest_supply":nearest_s,
            "atr":atr,"last_close":last,"note":"Elliott context is a swing-sequence heuristic; harmonic matches use approximate pivot ratios. Confirm manually."}
