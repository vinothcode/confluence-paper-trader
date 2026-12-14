from __future__ import annotations

import gzip
import io
import requests
import pandas as pd
import streamlit as st

MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
INDEX_FILES = {
    "NIFTY 50": "ind_nifty50list.csv",
    "NIFTY NEXT 50": "ind_niftynext50list.csv",
    "NIFTY 100": "ind_nifty100list.csv",
    "NIFTY 200": "ind_nifty200list.csv",
    "NIFTY 500": "ind_nifty500list.csv",
    "NIFTY MIDCAP 50": "ind_niftymidcap50list.csv",
    "NIFTY MIDCAP 100": "ind_niftymidcap100list.csv",
    "NIFTY MIDCAP 150": "ind_niftymidcap150list.csv",
    "NIFTY SMALLCAP 50": "ind_niftysmallcap50list.csv",
    "NIFTY SMALLCAP 100": "ind_niftysmallcap100list.csv",
    "NIFTY SMALLCAP 250": "ind_niftysmallcap250list.csv",
    "NIFTY BANK": "ind_niftybanklist.csv",
    "NIFTY FINANCIAL SERVICES": "ind_niftyfinancelist.csv",
    "NIFTY IT": "ind_niftyitlist.csv",
    "NIFTY AUTO": "ind_niftyautolist.csv",
    "NIFTY PHARMA": "ind_niftypharmalist.csv",
    "NIFTY FMCG": "ind_niftyfmcglist.csv",
    "NIFTY METAL": "ind_niftymetallist.csv",
    "NIFTY REALTY": "ind_niftyrealtylist.csv",
    "NIFTY ENERGY": "ind_niftyenergylist.csv",
    "NIFTY INFRA": "ind_niftyinfralist.csv",
    "NIFTY PSU BANK": "ind_niftypsubanklist.csv",
    "NIFTY PRIVATE BANK": "ind_nifty_privatebanklist.csv",
    "NIFTY HEALTHCARE": "ind_niftyhealthcarelist.csv",
    "NIFTY CONSUMER DURABLES": "ind_niftyconsumerdurableslist.csv",
    "NIFTY OIL & GAS": "ind_niftyoilgaslist.csv",
}
BASE = "https://www.niftyindices.com/IndexConstituent/"


def _csv(url: str) -> pd.DataFrame:
    response = requests.get(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/csv,*/*"}, timeout=25)
    response.raise_for_status()
    return pd.read_csv(io.BytesIO(response.content))


@st.cache_data(ttl=86400, show_spinner=False)
def load_nse_universe():
    notes = []
    response = requests.get(MASTER_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    response.raise_for_status()
    master = pd.read_json(io.BytesIO(gzip.decompress(response.content)))
    required = {"segment", "instrument_type", "trading_symbol"}
    if not required.issubset(master.columns):
        raise RuntimeError("Instrument master missing columns: " + ", ".join(sorted(required - set(master.columns))))
    equities = master[(master["segment"].astype(str) == "NSE_EQ") & (master["instrument_type"].astype(str).str.upper() == "EQ")].copy()
    if equities.empty:
        raise RuntimeError("No NSE_EQ equity instruments found in the Upstox instrument master.")
    equities["symbol"] = equities["trading_symbol"].astype(str).str.strip().str.upper()
    equities = equities[equities["symbol"].ne("") & equities["symbol"].ne("NAN")]
    universe = pd.DataFrame({"symbol": sorted(equities["symbol"].unique())})
    universe["sector"] = "Unclassified"
    membership = {symbol: set() for symbol in universe["symbol"]}

    try:
        broad = _csv(BASE + INDEX_FILES["NIFTY 500"])
        symbol_col = next((c for c in broad.columns if c.strip().lower() == "symbol"), None)
        industry_col = next((c for c in broad.columns if c.strip().lower() in {"industry", "sector"}), None)
        if symbol_col and industry_col:
            broad[symbol_col] = broad[symbol_col].astype(str).str.strip().str.upper()
            sector_map = dict(zip(broad[symbol_col], broad[industry_col].fillna("Unclassified").astype(str)))
            universe["sector"] = universe["symbol"].map(sector_map).fillna("Unclassified")
        notes.append("NIFTY 500 industry classification loaded")
    except Exception as exc:
        notes.append("NIFTY 500 sector file unavailable: " + str(exc)[:120])

    for index_name, filename in INDEX_FILES.items():
        try:
            frame = _csv(BASE + filename)
            symbol_col = next((c for c in frame.columns if c.strip().lower() == "symbol"), None)
            if not symbol_col:
                notes.append(index_name + ": Symbol column missing")
                continue
            symbols = frame[symbol_col].dropna().astype(str).str.strip().str.upper().unique()
            for symbol in symbols:
                if symbol in membership:
                    membership[symbol].add(index_name)
            notes.append(index_name + " loaded")
        except Exception as exc:
            notes.append(index_name + " unavailable: " + str(exc)[:100])

    universe["indices"] = universe["symbol"].map(lambda s: "|".join(sorted(membership.get(s, set()))))
    return universe.sort_values(["sector", "symbol"]).reset_index(drop=True), notes
