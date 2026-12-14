from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "paper_trader.db"

st.set_page_config(
    page_title="Confluence Paper Trader",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
.block-container {padding-top: 1.4rem; padding-bottom: 2rem; max-width: 1500px;}
[data-testid="stMetric"] {background:#fff;border:1px solid #e7ebf2;padding:14px;border-radius:12px;}
div[data-testid="stVerticalBlock"] div[ data-testid="stForm"] {background:#fff;}
.small-muted {color:#64748b;font-size:.86rem;}
</style>
""", unsafe_allow_html=True)


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with db() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            symbol TEXT NOT NULL,
            asset_type TEXT NOT NULL,
            side TEXT NOT NULL,
            instrument TEXT NOT NULL,
            expiry TEXT,
            strike REAL,
            quantity INTEGER NOT NULL,
            entry_price REAL NOT NULL,
            mark_price REAL NOT NULL,
            stop_loss REAL,
            target REAL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            exit_price REAL,
            closed_at TEXT,
            notes TEXT
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS watchlist (
            symbol TEXT PRIMARY KEY,
            asset_type TEXT NOT NULL
        )""")
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('starting_capital','1000000')")


def setting(key: str, default: str) -> str:
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def load_positions(status: str | None = None) -> pd.DataFrame:
    query = "SELECT * FROM positions"
    params: tuple[Any, ...] = ()
    if status:
        query += " WHERE status=?"
        params = (status,)
    query += " ORDER BY id DESC"
    with db() as conn:
        return pd.read_sql_query(query, conn, params=params)


def signed_pnl(row: pd.Series, price: float | None = None) -> float:
    mark = float(price if price is not None else row["mark_price"])
    direction = 1 if row["side"] == "LONG" else -1
    return (mark - float(row["entry_price"])) * int(row["quantity"]) * direction


def fmt_money(value: float) -> str:
    return f"₹{value:,.2f}"


init_db()
st.title("📊 Confluence Paper Trader")
st.caption("NSE F&O stocks and indices · Simulated execution only · No real broker orders")

with st.sidebar:
    st.header("Workspace")
    page = st.radio(
        "Navigation",
        ["Overview", "Paper Trade", "Open Positions", "Trade History", "Watchlist", "Analysis Lab", "Settings"],
        label_visibility="collapsed",
    )
    st.divider()
    st.caption("PAPER MODE")
    st.success("Real-money order placement is disabled.")
    st.caption(f"Database: {DB_PATH.name}")

capital = float(setting("starting_capital", "1000000"))
positions_all = load_positions()
open_df = positions_all[positions_all["status"] == "OPEN"] if not positions_all.empty else pd.DataFrame()
closed_df = positions_all[positions_all["status"] == "CLOSED"] if not positions_all.empty else pd.DataFrame()
realized = 0.0
if not closed_df.empty:
    realized = sum(signed_pnl(r, float(r["exit_price"])) for _, r in closed_df.iterrows())
unrealized = 0.0
exposure = 0.0
if not open_df.empty:
    unrealized = sum(signed_pnl(r) for _, r in open_df.iterrows())
    exposure = sum(float(r["mark_price"]) * int(r["quantity"]) for _, r in open_df.iterrows())
equity = capital + realized + unrealized
available = equity - exposure

if page == "Overview":
    st.subheader("Portfolio overview")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Virtual equity", fmt_money(equity))
    c2.metric("Available funds*", fmt_money(available))
    c3.metric("Unrealized P&L", fmt_money(unrealized), delta=fmt_money(unrealized))
    c4.metric("Realized P&L", fmt_money(realized), delta=fmt_money(realized))
    st.caption("*Approximate cash accounting; option/futures margin and contract multipliers are not yet modelled.")
    left, right = st.columns([1.4, 1])
    with left:
        st.markdown("#### Open paper positions")
        if open_df.empty:
            st.info("No open positions. Create a simulated trade from **Paper Trade**.")
        else:
            view = open_df[["symbol","asset_type","side","instrument","quantity","entry_price","mark_price","stop_loss","target"]].copy()
            view["Unrealized P&L"] = open_df.apply(signed_pnl, axis=1)
            st.dataframe(view, use_container_width=True, hide_index=True)
    with right:
        st.markdown("#### Portfolio P&L")
        if closed_df.empty and open_df.empty:
            st.info("Your P&L chart will appear after paper trades are recorded.")
        else:
            chart = pd.DataFrame({"Type":["Realized","Unrealized"],"P&L":[realized,unrealized]})
            fig = px.bar(chart, x="Type", y="P&L", color="Type", color_discrete_map={"Realized":"#2563EB","Unrealized":"#0F9D75"})
            fig.update_layout(showlegend=False, margin=dict(l=10,r=10,t=20,b=10), height=280)
            st.plotly_chart(fig, use_container_width=True)
    st.markdown("#### Recent activity")
    if positions_all.empty:
        st.caption("No trade activity yet.")
    else:
        st.dataframe(positions_all.head(8), use_container_width=True, hide_index=True)

elif page == "Paper Trade":
    st.subheader("Create simulated order")
    st.warning("Paper fills use the reference price you enter. They are not exchange-confirmed fills.")
    with st.form("paper_order", clear_on_submit=True):
        a, b, c = st.columns(3)
        symbol = a.text_input("Symbol", placeholder="e.g. RELIANCE / NIFTY").strip().upper()
        asset_type = b.selectbox("Asset type", ["EQUITY", "INDEX", "FUTURE", "OPTION"])
        side = c.selectbox("Side", ["LONG", "SHORT"])
        d, e, f = st.columns(3)
        instrument = d.selectbox("Instrument", ["CASH", "FUTURES", "CALL (CE)", "PUT (PE)"])
        expiry = e.text_input("Expiry (optional)", placeholder="YYYY-MM-DD")
        strike = f.number_input("Strike (options)", min_value=0.0, step=50.0)
        g, h, i = st.columns(3)
        quantity = g.number_input("Quantity / units", min_value=1, value=1, step=1)
        entry = h.number_input("Reference entry price", min_value=0.0, value=0.0, step=0.05, format="%.2f")
        stop = i.number_input("Stop-loss (optional)", min_value=0.0, value=0.0, step=0.05, format="%.2f")
        j, k = st.columns(2)
        target = j.number_input("Target (optional)", min_value=0.0, value=0.0, step=0.05, format="%.2f")
        notes = k.text_input("Setup notes", placeholder="SMC / Elliott / MTF rationale")
        submitted = st.form_submit_button("Create paper position", type="primary", use_container_width=True)
        if submitted:
            if not symbol or entry <= 0:
                st.error("Enter a symbol and a positive reference entry price.")
            else:
                now = datetime.now(timezone.utc).isoformat()
                with db() as conn:
                    conn.execute("""
                    INSERT INTO positions(created_at,symbol,asset_type,side,instrument,expiry,strike,quantity,entry_price,mark_price,stop_loss,target,notes)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (now,symbol,asset_type,side,instrument,expiry or None,strike or None,int(quantity),float(entry),float(entry),stop or None,target or None,notes))
                st.success(f"Paper position created for {symbol}.")
                st.rerun()

elif page == "Open Positions":
    st.subheader("Open positions and mark-to-market")
    df = load_positions("OPEN")
    if df.empty:
        st.info("No open paper positions.")
    else:
        for _, row in df.iterrows():
            with st.container(border=True):
                top1, top2, top3, top4 = st.columns([2,1,1,1])
                top1.markdown(f"**{row['symbol']}** · {row['instrument']} · {row['side']}")
                top2.metric("Entry", fmt_money(float(row["entry_price"])))
                top3.metric("Mark", fmt_money(float(row["mark_price"])))
                pnl = signed_pnl(row)
                top4.metric("Unrealized", fmt_money(pnl), delta=fmt_money(pnl))
                with st.form(f"update_{int(row['id'])}"):
                    x, y, z = st.columns(3)
                    new_mark = x.number_input("Update mark price", min_value=0.0, value=float(row["mark_price"]), step=0.05, key=f"mark_{row['id']}")
                    close_price = y.number_input("Exit price (to close)", min_value=0.0, value=0.0, step=0.05, key=f"exit_{row['id']}")
                    close = z.form_submit_button("Close position")
                    update = st.form_submit_button("Update mark")
                    if close:
                        if close_price <= 0:
                            st.error("Enter a positive exit price.")
                        else:
                            with db() as conn:
                                conn.execute("UPDATE positions SET status='CLOSED',exit_price=?,closed_at=? WHERE id=?", (close_price,datetime.now(timezone.utc).isoformat(),int(row["id"])))
                            st.rerun()
                    elif update:
                        if new_mark <= 0:
                            st.error("Enter a positive mark price.")
                        else:
                            with db() as conn:
                                conn.execute("UPDATE positions SET mark_price=? WHERE id=?", (new_mark,int(row["id"])))
                            st.rerun()

elif page == "Trade History":
    st.subheader("Closed and open trade ledger")
    df = load_positions()
    if df.empty:
        st.info("No trades recorded.")
    else:
        st.dataframe(df, use_container_width=True, hide_index=True)
        closed = df[df["status"] == "CLOSED"].copy()
        if not closed.empty:
            closed["pnl"] = closed.apply(lambda r: signed_pnl(r, float(r["exit_price"])), axis=1)
            st.metric("Closed-trade net P&L", fmt_money(float(closed["pnl"].sum())))
            st.download_button("Download trade ledger CSV", df.to_csv(index=False).encode("utf-8"), "paper_trade_ledger.csv", "text/csv")

elif page == "Watchlist":
    st.subheader("Instrument watchlist")
    with st.form("watch_add", clear_on_submit=True):
        x, y = st.columns([2,1])
        watch_symbol = x.text_input("Symbol", placeholder="e.g. ABB / BANKNIFTY").strip().upper()
        watch_type = y.selectbox("Type", ["STOCK","INDEX"])
        add = st.form_submit_button("Add instrument")
        if add and watch_symbol:
            with db() as conn:
                conn.execute("INSERT OR REPLACE INTO watchlist(symbol,asset_type) VALUES(?,?)", (watch_symbol,watch_type))
            st.rerun()
    with db() as conn:
        watch = pd.read_sql_query("SELECT * FROM watchlist ORDER BY asset_type,symbol", conn)
    if watch.empty:
        st.info("Add stocks and indices to build your scanner universe.")
    else:
        st.dataframe(watch, use_container_width=True, hide_index=True)
        remove = st.selectbox("Remove symbol", [""] + watch["symbol"].tolist())
        if st.button("Remove selected", disabled=not remove):
            with db() as conn:
                conn.execute("DELETE FROM watchlist WHERE symbol=?", (remove,))
            st.rerun()

elif page == "Analysis Lab":
    st.subheader("Analysis Lab")
    st.info("This workspace is reserved for the integrated market-analysis engines. The current repository foundation does not invent market prices, Greeks, Elliott counts or SMC events.")
    st.markdown("""
    **Planned analysis panels**
    - Elliott Wave: impulse/corrective candidate counts and alternate scenarios
    - SMC: BOS, CHoCH, order blocks, FVG and liquidity sweeps
    - MTF: 1D, 4H, 1H, 15m and 5m alignment
    - Options: OI, PCR, IV and Greeks from a configured live/data source
    - Confluence: transparent score breakdown and conflicting evidence
    """)
    st.caption("Market-data integration is the next implementation stage. Paper orders remain manual-reference simulations until then.")

elif page == "Settings":
    st.subheader("Paper portfolio settings")
    new_capital = st.number_input("Virtual starting capital (₹)", min_value=1000.0, value=capital, step=10000.0)
    if st.button("Save starting capital", type="primary"):
        set_setting("starting_capital", str(new_capital))
        st.success("Starting capital saved.")
        st.rerun()
    st.divider()
    st.markdown("#### Market-data connection")
    token_present = bool(os.getenv("UPSTOX_ACCESS_TOKEN") or st.secrets.get("UPSTOX_ACCESS_TOKEN", ""))
    st.write("Upstox token:", "Configured" if token_present else "Not configured")
    st.caption("Do not paste API tokens into chat or commit them to GitHub. Configure them in Streamlit Cloud → App settings → Secrets.")
    st.code('UPSTOX_ACCESS_TOKEN = "your_token_here"', language="toml")
    st.markdown("#### Data and execution boundaries")
    st.write("- Execution mode: paper only")
    st.write("- Broker order placement: disabled")
    st.write("- Local database: SQLite")
    st.write("- Hosted persistence: configure managed PostgreSQL before production use")
