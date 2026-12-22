"""Harmonic PRZ + supply/demand strategy engine.

The former SMC/Elliott/indicator confluence engine is replaced by a
pattern-completion and zone-confluence model. All outputs are research signals.
"""
from __future__ import annotations
import numpy as np
import pandas as pd

PATTERNS = {
    "Gartley": {"b": (0.618,0.618), "d": (0.786,0.786), "bc": (1.272,1.618)},
    "Bat": {"b": (0.382,0.500), "d": (0.886,0.886), "bc": (1.618,2.618)},
    "Alternate Bat": {"b": (0.382,0.500), "d": (1.130,1.130), "bc": (1.618,2.618)},
    "Butterfly": {"b": (0.786,0.786), "d": (1.270,1.270), "bc": (1.618,2.240)},
    "Crab": {"b": (0.382,0.618), "d": (1.618,1.618), "bc": (2.240,3.618)},
    "Deep Crab": {"b": (0.886,0.886), "d": (1.618,1.618), "bc": (2.240,3.618)},
}

def _pivots(d, left=4, right=4):
    h=d.high.to_numpy(float); l=d.low.to_numpy(float); out=[]
    for i in range(left,len(d)-right):
        if h[i] >= np.max(h[i-left:i+right+1]): out.append((i,"H",float(h[i])))
        if l[i] <= np.min(l[i-left:i+right+1]): out.append((i,"L",float(l[i])))
    out.sort(key=lambda x:x[0])
    clean=[]
    for p in out:
        if clean and clean[-1][1]==p[1]:
            if (p[1]=="H" and p[2]>clean[-1][2]) or (p[1]=="L" and p[2]<clean[-1][2]): clean[-1]=p
        elif not clean or p[0] != clean[-1][0]: clean.append(p)
    return clean

def _near_ratio(value, bounds, tol):
    lo,hi=bounds
    return lo*(1-tol) <= value <= hi*(1+tol)

def _harmonic_candidates(d, left=4, right=4, tolerance=0.06):
    ps=_pivots(d,left,right); found=[]
    for k in range(5,len(ps)+1):
        q=ps[k-5:k]; types=[x[1] for x in q]
        if types not in (["L","H","L","H","L"],["H","L","H","L","H"]): continue
        X,A,B,C,D=[x[2] for x in q]
        xa,ab,bc=abs(A-X),abs(A-B),abs(C-B)
        if min(xa,ab,bc)<=0: continue
        b_ratio=ab/xa; c_ratio=bc/ab
        bullish=types[0]=="L"
        direction="BULLISH" if bullish else "BEARISH"
        # XA retracement/extension projections and BC extension form a PRZ cluster.
        for name,rules in PATTERNS.items():
            if not _near_ratio(b_ratio,rules["b"],tolerance): continue
            if not (0.382*(1-tolerance) <= c_ratio <= 0.886*(1+tolerance)): continue
            d_ratio=(A-D)/xa if bullish else (D-A)/xa
            if not _near_ratio(d_ratio,(rules["d"][0],rules["d"][1]),tolerance): continue
            bc_ext=abs(C-D)/bc
            if not _near_ratio(bc_ext,rules["bc"],tolerance): continue
            # The actual D pivot is the completion; estimate PRZ bounds from the XA level
            # and BC projection, then keep a narrow tolerance envelope around the cluster.
            xa_level=A-rules["d"][0]*xa if bullish else A+rules["d"][0]*xa
            bc_level=C-rules["bc"][0]*bc if bullish else C+rules["bc"][0]*bc
            abcd_level=C-ab if bullish else C+ab
            levels=np.array([D,xa_level,bc_level,abcd_level],dtype=float)
            center=float(np.median(levels))
            spread=max(float(np.max(levels)-np.min(levels)),abs(center)*0.001)
            found.append({"pattern":name,"direction":direction,"X":X,"A":A,"B":B,"C":C,"D":D,
                          "D_index":q[-1][0],"prz_low":center-spread/2,"prz_high":center+spread/2,
                          "ratio_b":b_ratio,"ratio_c":c_ratio,"ratio_bc":bc_ext,
                          "ratio_d":d_ratio,"completion":D})
    # 5-0: BC is 1.618–2.24 of AB; D PRZ combines the 50% BC retracement
    # with the Reciprocal AB=CD completion. The actual D pivot must sit near that cluster.
    for k in range(5,len(ps)+1):
        q=ps[k-5:k]; types=[x[1] for x in q]
        if types not in (["L","H","L","H","L"],["H","L","H","L","H"]): continue
        X,A,B,C,D=[x[2] for x in q]
        ab=abs(B-A); bc=abs(C-B)
        if min(ab,bc)<=0: continue
        ext=bc/ab
        if not (1.618*(1-tolerance) <= ext <= 2.24*(1+tolerance)): continue
        direction="BULLISH" if types[0]=="L" else "BEARISH"
        # Halfway retracement of BC and reciprocal AB=CD project the completion.
        d50=C-0.5*(C-B)
        drec=C-ab if direction=="BULLISH" else C+ab
        cluster_low=min(d50,drec); cluster_high=max(d50,drec)
        allowance=max(abs(C)*0.002,ab*tolerance)
        if D < cluster_low-allowance or D > cluster_high+allowance: continue
        found.append({"pattern":"5-0","direction":direction,"X":X,"A":A,"B":B,"C":C,"D":D,
                      "D_index":q[-1][0],"prz_low":cluster_low-allowance/2,
                      "prz_high":cluster_high+allowance/2,"ratio_b":np.nan,
                      "ratio_c":np.nan,"ratio_bc":ext,"ratio_d":abs(D-d50)/max(bc,1e-9),
                      "completion":D})
    # AB=CD candidate as a separate structure, only if latest 4 pivots alternate.
    for k in range(4,len(ps)+1):
        q=ps[k-4:k]; types=[x[1] for x in q]
        if types not in (["L","H","L","H"],["H","L","H","L"]): continue
        A,B,C,D=[x[2] for x in q]
        ab,cd=abs(A-B),abs(C-D)
        if ab>0 and abs(cd/ab-1)<=tolerance:
            direction="BEARISH" if types[0]=="H" else "BULLISH"
            spread=max(abs(D)*0.001,abs(cd-ab)*0.5)
            found.append({"pattern":"AB=CD","direction":direction,"X":np.nan,"A":A,"B":B,"C":C,"D":D,
                          "D_index":q[-1][0],"prz_low":D-spread,"prz_high":D+spread,
                          "ratio_b":np.nan,"ratio_c":np.nan,"ratio_bc":np.nan,
                          "ratio_d":cd/ab,"completion":D})
    # Keep the latest completion per pattern/direction.
    latest={}
    for p in found: latest[(p["pattern"],p["direction"])]=p
    return list(latest.values())

def _supply_demand(d, lookback=180, atr_period=14, base_max=4):
    tr=pd.concat([d.high-d.low,(d.high-d.close.shift()).abs(),(d.low-d.close.shift()).abs()],axis=1).max(axis=1)
    atr=tr.rolling(atr_period).mean(); zones=[]
    start=max(atr_period+base_max+2,len(d)-lookback)
    for i in range(start,len(d)-1):
        a=float(atr.iloc[i])
        if not np.isfinite(a) or a<=0: continue
        for n in range(1,base_max+1):
            base=d.iloc[i-n:i]
            lo=float(base.low.min()); hi=float(base.high.max())
            if hi-lo>1.15*a: continue
            impulse=d.iloc[i]; body=abs(float(impulse.close-impulse.open))
            if body<1.15*a: continue
            if impulse.close>hi:
                typ="DEMAND"
            elif impulse.close<lo:
                typ="SUPPLY"
            else: continue
            later=d.iloc[i+1:]
            tested=bool(((later.low<=hi)&(later.high>=lo)).any())
            zones.append({"type":typ,"low":lo,"high":hi,"formed_at":str(d.index[i]),
                          "impulse_atr":body/a,"fresh":not tested,"tested":tested})
            break
    # Consolidate overlapping same-side zones.
    merged=[]
    for z in zones:
        m=next((x for x in merged if x["type"]==z["type"] and min(x["high"],z["high"])>=max(x["low"],z["low"])),None)
        if m is None: merged.append(z.copy())
        else:
            m["low"]=min(m["low"],z["low"]); m["high"]=max(m["high"],z["high"])
            m["impulse_atr"]=max(m["impulse_atr"],z["impulse_atr"])
            m["fresh"]=m["fresh"] and z["fresh"]; m["tested"]=not m["fresh"]
    return merged[-30:]

def _price_rejection(entry_frame, direction, low, high):
    if entry_frame is None or len(entry_frame)<1: return False
    x=entry_frame.iloc[-1]
    intersects=float(x.low)<=high and float(x.high)>=low
    if direction=="BULLISH":
        return intersects and float(x.close)>float(x.open) and float(x.close)>=low
    return intersects and float(x.close)<float(x.open) and float(x.close)<=high

def analyse_confluence(frame: pd.DataFrame, entry_frame: pd.DataFrame|None=None,
                       pivot_left=4,pivot_right=4,ratio_tolerance=.06) -> dict:
    """Compatibility name; now returns Harmonic PRZ/S&D analysis, not old confluence."""
    required={"open","high","low","close"}
    if frame is None or frame.empty or not required.issubset(frame.columns):
        return {"error":"OHLC frame is empty or missing required columns."}
    d=frame.copy().reset_index(drop=True)
    for c in required: d[c]=pd.to_numeric(d[c],errors="coerce")
    d=d.dropna(subset=list(required)).reset_index(drop=True)
    if len(d)<100: return {"error":f"Need at least 100 candles; found {len(d)}."}
    zones=_supply_demand(d); patterns=_harmonic_candidates(d,pivot_left,pivot_right,ratio_tolerance)
    last=float(d.close.iloc[-1]); setups=[]
    for p in patterns:
        ztype="DEMAND" if p["direction"]=="BULLISH" else "SUPPLY"
        for z in zones:
            if z["type"]!=ztype: continue
            overlap=max(0.0,min(p["prz_high"],z["high"])-max(p["prz_low"],z["low"]))
            width=max(p["prz_high"],z["high"])-min(p["prz_low"],z["low"])
            if overlap<=0 or width<=0: continue
            overlap_pct=overlap/width*100
            center=(p["prz_low"]+p["prz_high"])/2
            dist=abs(last-center)/max(last,1e-9)*100
            rejection=_price_rejection(entry_frame,p["direction"],p["prz_low"],p["prz_high"])
            score=min(100,45+overlap_pct*.30+(12 if z["fresh"] else 0)+min(z["impulse_atr"],3)*5)
            setups.append({**p,"zone_type":ztype,"zone_low":z["low"],"zone_high":z["high"],
                           "zone_fresh":z["fresh"],"zone_impulse_atr":z["impulse_atr"],
                           "overlap_pct":round(overlap_pct,1),"distance_pct":round(dist,2),
                           "score":round(score,1),"price_action_confirmed":bool(rejection),
                           "trade_valid":bool(rejection and dist<=1.5 and score>=65)})
    setups.sort(key=lambda x:(x["trade_valid"],x["score"]),reverse=True)
    best=setups[0] if setups else None
    # A setup can be displayed as WATCH even when no entry confirmation exists.
    direction=best["direction"] if best else "NEUTRAL"
    return {"direction":direction,"confluence_score":int(best["score"]) if best else 0,
            "patterns":patterns,"setups":setups,"best_setup":best,
            "supply_zones":[z for z in zones if z["type"]=="SUPPLY"],
            "demand_zones":[z for z in zones if z["type"]=="DEMAND"],
            "nearest_demand":max((z for z in zones if z["type"]=="DEMAND" and z["high"]<last),key=lambda z:z["high"],default=None),
            "nearest_supply":min((z for z in zones if z["type"]=="SUPPLY" and z["low"]>last),key=lambda z:z["low"],default=None),
            "trade_valid":bool(best and best["trade_valid"]),
            "entry_status":"CONFIRMED" if best and best["trade_valid"] else "WATCH" if best else "NO_CONFLUENCE",
            "note":"Harmonic PRZ must overlap matching supply/demand. Entry requires a rejection candle in the PRZ; no SMC/Elliott scoring is used."}
