from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
import plotly.express as px
import requests
from dotenv import load_dotenv
import streamlit as st
try:
    from streamlit_autorefresh import st_autorefresh
    AUTO_REFRESH_AVAILABLE = True
except ImportError:
    AUTO_REFRESH_AVAILABLE = False
    def st_autorefresh(*args, **kwargs):
        return 0
from scanner_engine import scan_universe, token_value, instrument_master, candles

APP_DIR = Path(__file__).resolve().parent
load_dotenv(APP_DIR / ".env")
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
            asset_type TEXT NOT NULL,
            sector TEXT DEFAULT 'Unclassified',
            indices TEXT DEFAULT ''
        )""")
        watch_cols = {row["name"] for row in conn.execute("PRAGMA table_info(watchlist)").fetchall()}
        if "sector" not in watch_cols:
            conn.execute("ALTER TABLE watchlist ADD COLUMN sector TEXT DEFAULT 'Unclassified'")
        if "indices" not in watch_cols:
            conn.execute("ALTER TABLE watchlist ADD COLUMN indices TEXT DEFAULT ''")
        conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('starting_capital','1000000')")

        # Safe additive migrations for existing SQLite installations.
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(positions)").fetchall()}
        for column, definition in {
            "trade_type": "TEXT DEFAULT 'Intraday'",
            "strategy_name": "TEXT",
            "hedge_group": "TEXT",
            "option_type": "TEXT",
            "instrument_key": "TEXT",
            "product_code": "TEXT",
        }.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE positions ADD COLUMN {column} {definition}")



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

def upstox_margin(instruments):
    token = os.getenv('UPSTOX_ACCESS_TOKEN', '')
    try:
        token = st.secrets.get('UPSTOX_ACCESS_TOKEN', token) or token
    except Exception:
        pass
    if not token:
        raise RuntimeError('Configure UPSTOX_ACCESS_TOKEN in Streamlit Secrets or .env.')
    if not instruments or len(instruments) > 20:
        raise ValueError('Upstox margin API accepts 1 to 20 instruments per request.')
    keys = [item['instrument_key'] for item in instruments]
    if len(keys) != len(set(keys)):
        raise ValueError('Duplicate instrument keys are not allowed in one Upstox margin request.')
    response = requests.post('https://api.upstox.com/v2/charges/margin',
        headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json', 'Content-Type': 'application/json'},
        json={'instruments': instruments}, timeout=20)
    try:
        body = response.json()
    except ValueError:
        body = {'message': response.text[:400]}
    if response.status_code != 200 or body.get('status') != 'success':
        raise RuntimeError('Upstox margin API error: ' + str(body))
    data = body.get('data') or {}
    return {'required_margin': float(data.get('required_margin') or 0),
            'final_margin': float(data.get('final_margin') or data.get('required_margin') or 0),
            'raw': body}

def allocation_value(trade_type):
    defaults = {'Intraday': 250000, 'Swing': 250000, 'Option Hedging': 500000}
    key = 'allocation_' + trade_type.lower().replace(' ', '_')
    return float(setting(key, str(defaults[trade_type])))

def margin_reserved(trade_type):
    with db() as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS margin_reservations (group_id TEXT PRIMARY KEY, trade_type TEXT, margin REAL, created_at TEXT)')
        rows = conn.execute('''SELECT r.margin FROM margin_reservations r WHERE r.trade_type=? AND EXISTS (SELECT 1 FROM positions p WHERE p.hedge_group=r.group_id AND p.status='OPEN')''', (trade_type,)).fetchall()
    return sum(float(row['margin'] or 0) for row in rows)

def margin_allowed(trade_type, required):
    allocation = allocation_value(trade_type)
    defaults = {"Intraday": 100000, "Swing": 150000, "Option Hedging": 250000}
    per_trade_key = "per_trade_" + trade_type.lower().replace(" ", "_")
    per_trade_cap = float(setting(per_trade_key, str(defaults[trade_type])))
    used = margin_reserved(trade_type)
    remaining = max(0, allocation - used)
    return required <= remaining and required <= per_trade_cap, allocation, used, remaining, per_trade_cap


init_db()
st.title("📊 Confluence Paper Trader")
st.caption("NSE F&O stocks and indices · Simulated execution only · No real broker orders")

with st.sidebar:
    st.header("Workspace")
    page = st.radio(
        "Navigation",
        ["Overview", "Paper Trade", "Intraday Strategy Research", "Historical Backtest", "Open Positions", "Trade History", "Watchlist", "ML Learning Lab", "Analysis Lab", "Auto Paper Trading", "Settings"],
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


elif page == "Intraday Strategy Research":
    st.subheader("Historical intraday strategy research")
    st.caption("NSE cash equities · Upstox 1-minute candles aggregated locally to 5- or 15-minute bars · Research only")
    st.info("₹10,00,000 starting capital · 1% risk per trade · Signals use completed candles and next-bar-open fills. Estimated NSE intraday charges use the Upstox basic plan plus 5 bps slippage per side. This research page never creates paper positions or sends broker orders.")
    from strategy_research import STRATEGIES, run_universe

    if not token_value():
        st.error("Configure UPSTOX_ACCESS_TOKEN in Streamlit Secrets or .env before downloading historical candles.")
    else:
        master = instrument_master()
        needed = {"segment", "instrument_type", "trading_symbol", "instrument_key"}
        if not needed.issubset(master.columns):
            st.error("Upstox instrument master is missing fields: " + ", ".join(sorted(needed - set(master.columns))))
        else:
            eligible = master[
                master.segment.astype(str).str.strip().str.upper().eq("NSE_EQ") &
                master.instrument_type.astype(str).str.strip().str.upper().eq("EQ") &
                master.trading_symbol.notna() & master.instrument_key.notna()
            ][["trading_symbol", "instrument_key"]].copy()
            eligible["label"] = eligible.trading_symbol.astype(str).str.strip().str.upper()
            eligible = eligible[eligible.label.ne("") & eligible.label.ne("NAN")].drop_duplicates("label").sort_values("label")
            eligible = eligible[["label", "instrument_key"]].reset_index(drop=True)
            with db() as conn:
                watch = pd.read_sql_query("SELECT symbol FROM watchlist ORDER BY symbol", conn)
            watch_symbols = set(watch.symbol.astype(str).str.strip().str.upper().str.replace(r"(-EQ|\.NS)$", "", regex=True)) if not watch.empty else set()
            eligible["match_key"] = eligible.label.str.replace(r"(-EQ|\.NS)$", "", regex=True)

            scope = st.radio("Universe", ["One stock", "All NSE stocks", "Watchlist"], horizontal=True, key="research_scope")
            c1, c2, c3 = st.columns(3)
            if scope == "One stock":
                symbol = c1.selectbox("NSE stock", eligible.label.tolist(), key="research_symbol")
                selected = eligible[eligible.label.eq(symbol)].copy()
            elif scope == "Watchlist":
                selected = eligible[eligible.match_key.isin(watch_symbols)].copy()
                c1.metric("Mapped watchlist stocks", f"{len(selected):,}")
            else:
                selected = eligible.copy()
                c1.metric("NSE cash equities", f"{len(selected):,}")

            timeframe = c2.selectbox("Signal timeframe", ["5-minute", "15-minute"], key="research_timeframe")
            cost_model = c3.selectbox("Costs and slippage", ["Include realistic costs", "Gross, without costs"], key="research_costs")
            chosen_strategies = st.multiselect("Strategies", STRATEGIES, default=STRATEGIES, key="research_strategies")
            st.caption("SMC is implemented as a close-confirmed 20-bar swing break with a directional candle body (a BOS proxy); order-block and liquidity-sweep patterns are not modelled.")
            left, right = st.columns(2)
            default_end = pd.Timestamp.now(tz="Asia/Kolkata").date()
            default_start = default_end.replace(day=1)
            start_date = left.date_input("Start date", value=default_start, min_value=datetime(2022, 1, 1).date(), max_value=default_end, key="research_start")
            end_date = right.date_input("End date", value=default_end, min_value=datetime(2022, 1, 1).date(), max_value=default_end, key="research_end")
            st.caption("The first run downloads 1-minute history into the persistent SQLite market cache. The first day of this month is the default start to keep whole-market scans within fewer Upstox requests. Progress and per-symbol errors are shown below. The chronological split uses the first 70% of candles for in-sample and the final 30% for out-of-sample evaluation.")
            if scope == "All NSE stocks":
                st.warning(f"This run will evaluate {len(selected):,} stocks × {len(chosen_strategies):,} strategies. Historical downloads are sequential and may take a while.")
            if st.button("Run strategy research", type="primary", use_container_width=True,
                         disabled=selected.empty or not chosen_strategies or start_date > end_date or end_date > default_end,
                         key="run_strategy_research"):
                summaries = []; trades = []; errors = []
                progress = st.progress(0.0, text="Starting market-history scan…")
                status = st.empty()
                def update_progress(done, total, symbol, result):
                    progress.progress(done / max(total, 1), text=f"{symbol}: {result} · {done:,}/{total:,} stocks")
                    status.caption(f"Latest: {symbol} — {result}")
                try:
                    summary_df, trade_df = run_universe(selected, chosen_strategies, start_date, end_date,
                                                        timeframe, progress=update_progress,
                                                        costs=(cost_model == "Include realistic costs"))
                    st.session_state["research_summary"] = summary_df
                    st.session_state["research_trades"] = trade_df
                except Exception as exc:
                    errors.append(str(exc))
                progress.empty()
                for message in errors:
                    st.error(message)

            summary_df = st.session_state.get("research_summary", pd.DataFrame())
            trade_df = st.session_state.get("research_trades", pd.DataFrame())
            if not summary_df.empty:
                st.markdown("#### Out-of-sample strategy comparison")
                valid = summary_df[summary_df.strategy.fillna("").ne("")].copy()
                if not valid.empty:
                    totals = valid.groupby("strategy", as_index=False).agg(
                        stocks_tested=("symbol", "nunique"), oos_trades=("oos_trades", "sum"),
                        oos_win_rate_pct=("oos_win_rate_%", "mean"), oos_profit_factor=("oos_profit_factor", "mean"),
                        oos_expectancy=("oos_expectancy", "mean"), oos_max_drawdown=("oos_max_drawdown", "mean"),
                        oos_average_r=("oos_average_r", "mean"), oos_sharpe=("oos_sharpe", "mean"),
                        mean_oos_net_pnl_per_stock=("oos_net_pnl", "mean"))
                    totals["rank"] = totals.mean_oos_net_pnl_per_stock.rank(method="min", ascending=False).astype(int)
                    totals = totals.sort_values(["rank", "strategy"])
                    st.dataframe(totals, use_container_width=True, hide_index=True)
                    st.download_button("Download strategy comparison CSV", totals.to_csv(index=False).encode("utf-8"),
                                       "intraday_strategy_comparison.csv", "text/csv")
                failed = summary_df[summary_df.error.fillna("").ne("")]
                if not failed.empty:
                    st.markdown("#### Download errors and data gaps")
                    st.dataframe(failed[["symbol", "error"]], use_container_width=True, hide_index=True)
                    st.download_button("Download scan diagnostics CSV", failed[["symbol", "error"]].to_csv(index=False).encode("utf-8"),
                                       "intraday_strategy_scan_errors.csv", "text/csv")
                st.markdown("#### Stock and strategy results")
                st.dataframe(summary_df, use_container_width=True, hide_index=True)
                st.download_button("Download stock results CSV", summary_df.to_csv(index=False).encode("utf-8"),
                                   "intraday_strategy_stock_results.csv", "text/csv")
            if not trade_df.empty:
                out = trade_df[trade_df.split.eq("out_of_sample")].copy()
                if not out.empty:
                    out["exit_day"] = pd.to_datetime(out.exit_time, utc=True).dt.date.astype(str)
                    daily = out.groupby(["strategy", "symbol", "exit_day"], as_index=False).net_pnl.sum()
                    daily = daily.groupby(["strategy", "exit_day"], as_index=False).net_pnl.mean()
                    daily["equity"] = daily.groupby("strategy").net_pnl.cumsum() + 1_000_000.0
                    st.markdown("#### Out-of-sample equity curves")
                    st.caption("Curves show mean per-stock daily P&L rebased to ₹10,00,000. Each stock is simulated independently; these are strategy comparisons, not a pooled portfolio allocation.")
                    fig = px.line(daily, x="exit_day", y="equity", color="strategy", markers=False,
                                  title="Out-of-sample average per-stock equity (₹)")
                    fig.update_layout(yaxis_title="Equity (₹)", xaxis_title="Exit date", hovermode="x unified")
                    st.plotly_chart(fig, use_container_width=True)
                st.markdown("#### Simulated trades")
                st.dataframe(trade_df, use_container_width=True, hide_index=True)
                st.download_button("Download simulated trades CSV", trade_df.to_csv(index=False).encode("utf-8"),
                                   "intraday_strategy_trades.csv", "text/csv")


elif page == "Historical Backtest":
    st.subheader("Historical paper-strategy backtest")
    st.caption("Replay up to the most recent 60 calendar days of Upstox historical 30-minute candles. This page does not create live positions or send broker orders.")
    from backtest_engine import replay, metrics
    from watchlist_universe import load_nse_universe
    master = instrument_master()
    required = {"segment","instrument_type","trading_symbol","instrument_key"}
    if not required.issubset(master.columns):
        st.error("Upstox instrument master is missing required fields.")
    else:
        master = master.copy()
        master["segment_norm"] = master["segment"].astype(str).str.strip().str.upper()
        master["type_norm"] = master["instrument_type"].astype(str).str.strip().str.upper()
        # Accept common Upstox master variants while still limiting the universe to NSE cash equities and indices.
        eligible = master[
            master["segment_norm"].isin(["NSE_EQ","NSE_INDEX"]) &
            master["instrument_key"].notna() &
            master["trading_symbol"].notna()
        ].copy()
        eligible["label"] = eligible["trading_symbol"].astype(str).str.strip().str.upper()
        eligible["match_key"] = eligible["label"].str.replace(r"(-EQ|\.NS)$","",regex=True)
        eligible = eligible[eligible["match_key"].ne("") & eligible["match_key"].ne("NAN")]
        eligible = eligible.drop_duplicates("match_key").sort_values("label")
        with db() as conn:
            watch = pd.read_sql_query("SELECT symbol, asset_type FROM watchlist ORDER BY symbol", conn)
        def _symbol_key(value):
            return str(value or "").strip().upper().replace(" ","").replace(".NS","").removesuffix("-EQ")
        watch["match_key"] = watch["symbol"].map(_symbol_key)
        watch_symbols = set(watch["match_key"]) - {""}
        watch_universe = eligible[eligible["match_key"].isin(watch_symbols)].copy()
        c0,c1,c2,c3 = st.columns([1.5,1,1,1])
        scope = c0.radio("Backtest universe", ["One stock / index","All stocks in Watchlist","Import / backtest by sector"], horizontal=False, key="bt_scope")
        days = c1.selectbox("Historical period (days)",[30,45,60],index=2,key="bt_days")
        rr = c2.selectbox("Reward / risk", [1.5,2.0,2.5,3.0],index=1,key="bt_rr")
        initial_equity = c3.number_input("Starting equity (₹)",min_value=10000.0,value=1000000.0,step=50000.0,key="bt_initial_equity")
        sector_universe = pd.DataFrame()
        selected_sector_names = []
        if scope == "One stock / index":
            chosen = st.selectbox("Stock / index",eligible["label"].tolist(),key="bt_symbol")
            selected_universe = eligible[eligible["label"]==chosen].copy()
        elif scope == "All stocks in Watchlist":
            selected_universe = watch_universe
            st.caption(f"Watchlist universe: {len(watch_symbols)} saved symbols; {len(selected_universe)} matched to the current Upstox instrument master.")
            if watch.empty:
                st.warning("Your watchlist is empty. Use Import / backtest by sector below, or import stocks from the Watchlist page.")
            elif selected_universe.empty:
                st.error("No watchlist symbols matched. Use Import / backtest by sector to load the official NSE universe and populate the watchlist.")
                st.write("Saved watchlist examples:", watch["symbol"].head(15).tolist())
                st.write("Available NSE master examples:", eligible["label"].head(15).tolist())
            missing = sorted(watch_symbols-set(selected_universe["match_key"]))
            if missing:
                st.warning(f"{len(missing)} watchlist symbol(s) could not be mapped and will be skipped: {', '.join(missing[:20])}" + (" ..." if len(missing)>20 else ""))
        else:
            st.markdown("#### Load NSE stocks with the same sector classification used in Watchlist")
            if st.button("Load / refresh NSE sector-wise stock universe",key="bt_load_sector_universe",use_container_width=True):
                try:
                    with st.spinner("Loading NSE equity symbols and NIFTY 500 sector classification..."):
                        uni, notes = load_nse_universe()
                    st.session_state["bt_sector_universe"] = uni
                    st.session_state["bt_sector_notes"] = notes
                    st.success(f"Loaded {len(uni):,} NSE equity symbols.")
                except Exception as exc:
                    st.error("Could not load sector-wise NSE universe: "+str(exc))
            sector_universe = st.session_state.get("bt_sector_universe",pd.DataFrame())
            if not sector_universe.empty:
                sector_names=sorted(x for x in sector_universe["sector"].dropna().astype(str).unique() if x)
                selected_sector_names=st.multiselect("Select sector(s)",sector_names,key="bt_sector_filter")
                filtered_sector=sector_universe[sector_universe["sector"].isin(selected_sector_names)].copy() if selected_sector_names else sector_universe.iloc[0:0].copy()
                filtered_sector["match_key"]=filtered_sector["symbol"].map(_symbol_key)
                selected_universe=eligible[eligible["match_key"].isin(set(filtered_sector["match_key"]))].copy()
                st.caption(f"{len(filtered_sector):,} NSE stocks in selected sectors; {len(selected_universe):,} mapped to Upstox instruments.")
                if st.button("Import selected sector stocks into Watchlist",disabled=filtered_sector.empty,key="bt_import_sector_stocks",use_container_width=True):
                    with db() as conn:
                        conn.executemany("""INSERT INTO watchlist(symbol,asset_type,sector,indices) VALUES(?,?,?,?)
                            ON CONFLICT(symbol) DO UPDATE SET asset_type=excluded.asset_type,sector=excluded.sector,indices=excluded.indices""",
                            [(str(r.symbol).upper(),"STOCK",str(r.sector),str(r.indices)) for r in filtered_sector.itertuples(index=False)])
                    st.success(f"Imported {len(filtered_sector):,} stocks from the selected sector(s) into Watchlist.")
                    st.rerun()
                if not selected_sector_names:
                    st.info("Select one or more sectors to prepare the backtest universe.")
            else:
                selected_universe=eligible.iloc[0:0].copy()
        modules = st.multiselect("Modules to test",["Intraday","Swing","Option Hedging"],default=["Intraday","Swing","Option Hedging"],key="bt_modules")
        trade_allocation = st.number_input("Capital allocated per simulated trade (₹)",min_value=1000.0,value=100000.0,step=10000.0,key="bt_trade_allocation")
        st.info("Intraday and Swing are simulated from 30-minute underlying candles. Equity value converts each trade's percentage return into cash P&L using the fixed per-trade allocation above. Option Hedging produces underlying directional candidates only; option premiums, Greeks and multi-leg payoff are not simulated.")
        if scope == "All stocks in Watchlist" and selected_universe.empty:
            st.error("No saved watchlist symbols matched. Choose Import / backtest by sector to load and import NSE stocks sector-wise.")
        if scope == "Import / backtest by sector" and selected_universe.empty:
            st.info("Load the sector-wise NSE universe and select at least one sector before starting the backtest.")
        if st.button("Run historical replay",type="primary",use_container_width=True,key="run_historical_replay",disabled=(selected_universe.empty or not modules)):
            all_trades=[]; signal_frames=[]; summaries=[]
            jobs=[(row.label,str(row.instrument_key),module) for row in selected_universe.itertuples(index=False) for module in modules]
            bar = st.progress(0.0,text="Loading historical candles for the selected universe...")
            for n,(symbol,ikey,module) in enumerate(jobs,1):
                try:
                    result = replay(ikey,symbol,module,int(days),float(rr))
                    if "error" in result:
                        summaries.append({"symbol":symbol,"module":module,"error":result["error"]})
                    else:
                        t = result["trades"]
                        if not t.empty:
                            all_trades.append(t)
                        if not result["signals"].empty:
                            signal_frames.append(result["signals"])
                        m = metrics(t)
                        summaries.append({"symbol":symbol,"module":module,"bars":result["bars"],"trades":m["count"],
                            "win_rate_%":round(m["win_rate"],2),"net_points":round(m["net_points"],2),
                            "profit_factor":round(m["profit_factor"],2) if pd.notna(m["profit_factor"]) else 0,
                            "max_drawdown_points":round(m["max_drawdown"],2),
                            "data_start":result["data_start"],"data_end":result["data_end"],"note":result["note"]})
                except Exception as exc:
                    summaries.append({"symbol":symbol,"module":module,"error":str(exc)[:250]})
                bar.progress(n/max(len(jobs),1),text=f"Completed {symbol} · {module} ({n}/{len(jobs)})")
            bar.empty()
            summary_df=pd.DataFrame(summaries)
            trades_df=pd.concat(all_trades,ignore_index=True) if all_trades else pd.DataFrame()
            signals_df=pd.concat(signal_frames,ignore_index=True) if signal_frames else pd.DataFrame()
            if not trades_df.empty:
                trades_df["cash_pnl"] = trades_df["return_pct"].astype(float) * float(trade_allocation) / 100.0
                trades_df["capital_allocation"] = float(trade_allocation)
                trades_df = trades_df.sort_values(["exit_time","symbol","module"]).reset_index(drop=True)
                trades_df["equity_value"] = float(initial_equity) + trades_df["cash_pnl"].cumsum()
            st.session_state["bt_summary"]=summary_df
            st.session_state["bt_trades"]=trades_df
            st.session_state["bt_signals"]=signals_df
            st.session_state["bt_equity_settings"]={"initial":float(initial_equity),"allocation":float(trade_allocation)}
            # Persist completed outcomes as ML research labels; no synthetic option P&L is stored.
            with db() as conn:
                conn.execute("""CREATE TABLE IF NOT EXISTS historical_ml_journal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, module TEXT, side TEXT,
                    signal_time TEXT, entry_time TEXT, exit_time TEXT, entry REAL, stop REAL,
                    target REAL, exit REAL, exit_reason TEXT, pnl_points REAL, return_pct REAL,
                    bars_held INTEGER, ema20 REAL, ema50 REAL, atr14 REAL, breakout_level REAL,
                    recorded_at TEXT)""")
                if not trades_df.empty:
                    now=datetime.now(timezone.utc).isoformat()
                    rows=[]
                    for r in trades_df.to_dict("records"):
                        rows.append((r.get("symbol"),r.get("module"),r.get("side"),r.get("signal_time"),
                            r.get("entry_time"),r.get("exit_time"),r.get("entry"),r.get("stop"),r.get("target"),
                            r.get("exit"),r.get("exit_reason"),r.get("pnl_points"),r.get("return_pct"),
                            r.get("bars_held"),r.get("ema20"),r.get("ema50"),r.get("atr14"),
                            r.get("breakout_level"),now))
                    conn.executemany("""INSERT INTO historical_ml_journal
                        (symbol,module,side,signal_time,entry_time,exit_time,entry,stop,target,exit,
                         exit_reason,pnl_points,return_pct,bars_held,ema20,ema50,atr14,breakout_level,recorded_at)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",rows)
        summary_df=st.session_state.get("bt_summary",pd.DataFrame())
        trades_df=st.session_state.get("bt_trades",pd.DataFrame())
        signals_df=st.session_state.get("bt_signals",pd.DataFrame())
        equity_settings=st.session_state.get("bt_equity_settings",{"initial":float(initial_equity),"allocation":float(trade_allocation)})
        if not summary_df.empty:
            st.markdown("#### Backtest results by stock and module")
            st.dataframe(summary_df,use_container_width=True,hide_index=True)
            st.download_button("Download stock-wise summary CSV",summary_df.to_csv(index=False).encode("utf-8"),"historical_backtest_summary.csv","text/csv")
        if not trades_df.empty:
            st.markdown("#### Portfolio equity curve")
            last_equity=float(trades_df["equity_value"].iloc[-1])
            total_cash_pnl=last_equity-float(equity_settings["initial"])
            k1,k2,k3=st.columns(3)
            k1.metric("Ending equity",fmt_money(last_equity),delta=fmt_money(total_cash_pnl))
            k2.metric("Net simulated cash P&L",fmt_money(total_cash_pnl))
            k3.metric("Completed trades",f"{len(trades_df):,}")
            curve=pd.concat([pd.DataFrame([{"exit_time":str(trades_df.iloc[0]["entry_time"]),"equity_value":float(equity_settings["initial"]),"symbol":"Starting equity"}]),trades_df[["exit_time","equity_value","symbol"]]],ignore_index=True)
            fig=px.line(curve,x="exit_time",y="equity_value",title="Portfolio equity value (₹)",hover_data=["symbol"])
            fig.update_traces(line=dict(width=3))
            fig.update_layout(yaxis_title="Equity value (₹)",xaxis_title="Trade exit time",hovermode="x unified")
            st.plotly_chart(fig,use_container_width=True)
            st.markdown("#### Historical simulated trades")
            st.dataframe(trades_df,use_container_width=True,hide_index=True)
            st.download_button("Download historical trade results CSV",trades_df.to_csv(index=False).encode("utf-8"),"historical_backtest_trades.csv","text/csv")
            st.success(f"Recorded {len(trades_df)} completed historical trade outcomes in the ML research journal.")
        else:
            st.info("No completed Intraday/Swing trades were generated in this replay.")
        if not signals_df.empty:
            st.markdown("#### Option-hedging underlying candidates (not option trades)")
            st.dataframe(signals_df,use_container_width=True,hide_index=True)
            st.download_button("Download option candidate signals CSV",signals_df.to_csv(index=False).encode("utf-8"),"historical_option_underlying_candidates.csv","text/csv")
        with db() as conn:
            journal_count=conn.execute("SELECT COUNT(*) FROM historical_ml_journal").fetchone()[0] if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='historical_ml_journal'").fetchone() else 0
        st.caption(f"Completed historical outcomes stored for future ML research: {journal_count}. SQLite persistence depends on the hosting environment; use managed persistent storage for long-term retention.")
    st.warning("Backtest assumptions: entries at the next 30-minute candle open; stop is checked before target if both occur in one candle; transaction costs, slippage, market impact and futures rollover are not included. Equity curve applies a fixed cash allocation to each completed trade's percentage return, processes exits chronologically, and does not reserve capital for overlapping trades; treat it as a comparative research curve, not a live portfolio simulation.")



elif page == "Paper Trade":
    st.subheader("Create trade")
    st.warning("Paper only. Upstox is used only to estimate margin; no broker orders are placed.")
    trade_type = st.radio("Trade option", ["Intraday", "Swing", "Option Hedging"], horizontal=True, key="paper_trade_type")
    st.markdown("#### Automatically select a stock / index setup")
    st.caption("Scans NSE F&O underlyings and selects the highest-scoring eligible setup for the chosen module. This fills the trade form; you must review and confirm the simulated trade.")
    auto_col, info_col = st.columns([1,2])
    if auto_col.button("Find best setup automatically", type="primary", use_container_width=True, key="paper_auto_pick"):
        if not token_value():
            st.error("Configure UPSTOX_ACCESS_TOKEN before running automatic stock selection.")
        else:
            try:
                with st.spinner("Scanning NSE F&O stocks and indices for the best setup..."):
                    scan_df, scan_errors, scan_total = scan_universe()
                if scan_df.empty:
                    st.warning("No valid setups were found. Check scanner diagnostics in Analysis Lab.")
                else:
                    eligible = scan_df.copy()
                    if trade_type == "Swing":
                        eligible = eligible[(eligible["daily"] == eligible["4h"]) & (eligible["score"] >= 65)]
                    else:
                        eligible = eligible[eligible["score"] >= 65]
                    eligible = eligible.sort_values(["score","structure_score"], ascending=False)
                    opened = set(load_positions("OPEN")["symbol"].astype(str)) if not load_positions("OPEN").empty else set()
                    eligible = eligible[~eligible["symbol"].astype(str).isin(opened)]
                    if eligible.empty:
                        st.warning("No eligible new setup after timeframe and duplicate-position filters.")
                    else:
                        pick = eligible.iloc[0]
                        st.session_state["paper_symbol"] = str(pick["symbol"])
                        st.session_state["paper_confluence_symbol"] = str(pick["symbol"])
                        st.session_state["paper_hedge_underlying"] = str(pick["symbol"])
                        st.session_state["paper_quantity"] = max(1, int(pick.get("lot_size",1)))
                        st.session_state["paper_side"] = str(pick["side"])
                        st.session_state["paper_entry"] = float(pick["entry"])
                        st.session_state["paper_stop"] = float(pick["stop"])
                        st.session_state["paper_target"] = float(pick["target"])
                        st.session_state["paper_instrument_key"] = str(pick["instrument_key"])
                        st.session_state["paper_asset_type"] = "FUTURE"
                        st.session_state["paper_instrument"] = "FUTURES"
                        st.session_state["paper_notes"] = (
                            f"Auto-selected {trade_type} | score={float(pick['score']):.0f} | "
                            f"structure={pick.get('structure_direction','NEUTRAL')} | "
                            f"BOS={pick.get('smc_bos','NONE')} | sweep={pick.get('liquidity_sweep','NONE')} | "
                            f"Elliott={pick.get('elliott_context','UNCLEAR')} | "
                            f"Harmonics={pick.get('harmonic_patterns','None')}"
                        )
                        st.session_state["paper_auto_pick_summary"] = {
                            "symbol": str(pick["symbol"]), "side": str(pick["side"]),
                            "score": float(pick["score"]), "structure_score": int(pick.get("structure_score",0)),
                            "entry": float(pick["entry"]), "stop": float(pick["stop"]),
                            "target": float(pick["target"]), "demand": str(pick.get("demand_zone","None")),
                            "supply": str(pick.get("supply_zone","None")), "key": str(pick["instrument_key"])
                        }
                        st.rerun()
            except Exception as exc:
                st.error("Automatic setup selection failed: " + str(exc))
    picked = st.session_state.get("paper_auto_pick_summary")
    if picked:
        info_col.success(f"Selected: {picked['symbol']} · {picked['side']} · Score {picked['score']:.0f}/98 · Entry {picked['entry']:.2f} · SL {picked['stop']:.2f} · Target {picked['target']:.2f}")
        st.caption(f"Demand zone: {picked['demand']} · Supply zone: {picked['supply']} · Structure score: {picked['structure_score']}/100")
    with st.expander("Pre-trade confluence analysis (shared by all three modules)", expanded=True):
        st.caption("Enter the equity/index underlying. The analysis uses the cached three-year daily history and refreshes missing candles from Upstox V3.")
        ca, cb = st.columns([3,1])
        confluence_symbol = ca.text_input("Underlying symbol for confluence check",placeholder="RELIANCE / NIFTY / BANKNIFTY",key="paper_confluence_symbol").strip().upper()
        run_confluence = cb.button("Analyse setup",type="primary",use_container_width=True)
        if run_confluence:
            try:
                from history_store import load_history
                from confluence_engine import analyse_confluence
                im = instrument_master()
                candidates = im[
                    (im["segment"].astype(str).isin(["NSE_EQ","NSE_INDEX"])) &
                    (im["instrument_type"].astype(str).str.upper().isin(["EQ","INDEX"])) &
                    (im["trading_symbol"].astype(str).str.upper()==confluence_symbol)
                ]
                if candidates.empty:
                    st.error("Symbol not found in the NSE equity/index instrument master.")
                else:
                    ikey=str(candidates.iloc[0]["instrument_key"])
                    with st.spinner("Loading and analysing three-year daily history..."):
                        hist=load_history(ikey,"1day",years=3,refresh=True)
                        cv=analyse_confluence(hist)
                    if "error" in cv:
                        st.warning(cv["error"])
                    else:
                        st.session_state["paper_confluence_result"]={"symbol":confluence_symbol,"analysis":cv}
            except Exception as exc:
                st.error("Confluence analysis failed: "+str(exc))
        cv_state=st.session_state.get("paper_confluence_result")
        if cv_state:
            cv=cv_state["analysis"]
            st.markdown("**Latest analysis: "+cv_state["symbol"]+"**")
            q1,q2,q3,q4=st.columns(4)
            q1.metric("Structure direction",cv["direction"])
            q2.metric("Confluence score",str(cv["confluence_score"])+"/100")
            q3.metric("BOS",cv["bos"])
            q4.metric("Liquidity sweep",cv["liquidity_sweep"])
            q5,q6,q7=st.columns(3)
            q5.metric("Elliott context",cv["elliott_context"])
            q6.metric("Harmonic patterns",", ".join(p["pattern"] for p in cv["harmonic_patterns"]) or "None")
            q7.metric("ATR (daily)",fmt_money(cv["atr"]))
            if cv["nearest_demand"]:
                st.info("Nearest demand: "+f'{cv["nearest_demand"]["low"]:.2f} – {cv["nearest_demand"]["high"]:.2f}'+(" · Fresh" if cv["nearest_demand"]["fresh"] else " · Retested"))
            if cv["nearest_supply"]:
                st.warning("Nearest supply: "+f'{cv["nearest_supply"]["low"]:.2f} – {cv["nearest_supply"]["high"]:.2f}'+(" · Fresh" if cv["nearest_supply"]["fresh"] else " · Retested"))
            st.caption(cv["note"])
    if trade_type in ("Intraday", "Swing"):
        with st.form("paper_order", clear_on_submit=True):
            a,b,c=st.columns(3)
            symbol=a.text_input("Symbol",placeholder="RELIANCE / NIFTY",key="paper_symbol").strip().upper()
            asset_type=b.selectbox("Asset type",["EQUITY","INDEX","FUTURE"],index=2,key="paper_asset_type")
            side=c.selectbox("Side",["LONG","SHORT"],key="paper_side")
            d,e,f=st.columns(3)
            instrument=d.selectbox("Instrument",["CASH","FUTURES"],index=1,key="paper_instrument")
            expiry=e.text_input("Expiry (optional)",placeholder="YYYY-MM-DD")
            quantity=f.number_input("Quantity (must match lot size for F&O)",min_value=1,value=1,step=1,key="paper_quantity")
            g,h,i=st.columns(3)
            entry=g.number_input("Reference entry price",min_value=0.0,value=0.0,step=0.05,key="paper_entry")
            stop=h.number_input("Stop-loss",min_value=0.0,value=0.0,step=0.05,key="paper_stop")
            target=i.number_input("Target",min_value=0.0,value=0.0,step=0.05,key="paper_target")
            instrument_key=st.text_input("Exact Upstox instrument_key",placeholder="NSE_EQ|... or NSE_FO|...",key="paper_instrument_key")
            product_code=st.selectbox("Upstox product",["I","D"],index=0 if trade_type=="Intraday" else 1,help="I = intraday; D = delivery/positional.")
            notes=st.text_input("Setup notes",placeholder="SMC / Elliott / MTF rationale",key="paper_notes")
            submitted=st.form_submit_button("Check Upstox margin and create paper trade",type="primary",use_container_width=True)
            if submitted:
                valid = bool(symbol and entry>0 and instrument_key.strip())
                valid = valid and not (stop>0 and ((side=="LONG" and stop>=entry) or (side=="SHORT" and stop<=entry)))
                valid = valid and not (target>0 and ((side=="LONG" and target<=entry) or (side=="SHORT" and target>=entry)))
                if not valid:
                    st.error("Check symbol, positive entry, instrument key and stop/target direction.")
                else:
                    try:
                        result=upstox_margin([{"instrument_key":instrument_key.strip(),"quantity":int(quantity),
                            "transaction_type":"BUY" if side=="LONG" else "SELL","product":product_code,"price":float(entry)}])
                        required=float(result["final_margin"])
                        allowed,alloc,used,remaining,per_trade_cap=margin_allowed(trade_type,required)
                        st.session_state["last_margin_result"]=result
                        st.metric("Upstox final margin",fmt_money(required))
                        if not allowed:
                            st.error("Trade blocked. Required margin "+fmt_money(required)+", remaining strategy allocation "+fmt_money(remaining)+", maximum per-trade margin "+fmt_money(per_trade_cap)+".")
                        else:
                            group_id=uuid4().hex[:12]
                            now=datetime.now(timezone.utc).isoformat()
                            with db() as conn:
                                conn.execute("""INSERT INTO positions(created_at,symbol,asset_type,side,instrument,expiry,quantity,entry_price,mark_price,stop_loss,target,notes,trade_type,hedge_group,instrument_key,product_code)
                                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                (now,symbol,asset_type,side,instrument,expiry or None,int(quantity),float(entry),float(entry),stop or None,target or None,notes,trade_type,group_id,instrument_key.strip(),product_code))
                                conn.execute("INSERT INTO margin_reservations(group_id,trade_type,margin,created_at) VALUES(?,?,?,?)",
                                    (group_id,trade_type,required,now))
                            st.success("Paper trade created. Margin reserved: "+fmt_money(required)+". Allocation: "+fmt_money(alloc)+".")
                            st.rerun()
                    except Exception as exc:
                        st.error("Margin check failed; no paper trade created. "+str(exc))
    else:
        st.markdown("#### Multi-leg option hedge")
        st.caption("Upstox calculates the complete basket margin (including any eligible hedge benefit). Enter the exact instrument key for every leg.")
        with st.form("option_hedge_form",clear_on_submit=True):
            a,b,c=st.columns(3)
            underlying=a.text_input("Underlying",placeholder="NIFTY / BANKNIFTY / RELIANCE",key="paper_hedge_underlying").strip().upper()
            expiry=b.text_input("Expiry",placeholder="YYYY-MM-DD")
            hedge_name=c.selectbox("Hedge strategy",["Bull Call Spread","Bear Put Spread","Bear Call Spread","Bull Put Spread","Long Straddle","Long Strangle","Iron Condor","Protective Put","Custom Multi-leg"])
            leg_count=st.selectbox("Number of legs",[2,3,4],index=1 if hedge_name in ["Iron Condor","Custom Multi-leg"] else 0)
            legs=[]
            for idx in range(int(leg_count)):
                st.markdown("**Leg "+str(idx+1)+"**")
                x1,x2,x3,x4,x5=st.columns(5)
                leg_side=x1.selectbox("Position",["BUY","SELL"],key="hedge_side_"+str(idx))
                right=x2.selectbox("Option",["CE","PE"],key="hedge_right_"+str(idx))
                strike_val=x3.number_input("Strike",min_value=0.0,step=50.0,key="hedge_strike_"+str(idx))
                premium=x4.number_input("Premium",min_value=0.0,step=0.05,key="hedge_premium_"+str(idx))
                lots=x5.number_input("Lots",min_value=1,value=1,step=1,key="hedge_lots_"+str(idx))
                leg_key=st.text_input("Upstox instrument_key",placeholder="NSE_FO|...",key="hedge_key_"+str(idx)).strip()
                legs.append((leg_side,right,strike_val,premium,int(lots),leg_key))
            lot_size=st.number_input("Units per lot (enter current exchange lot size)",min_value=1,value=1,step=1)
            hedge_notes=st.text_input("Hedge notes",placeholder="Expected range / adjustment plan")
            create_hedge=st.form_submit_button("Calculate basket margin and create hedge",type="primary",use_container_width=True)
            if create_hedge:
                keys=[leg[5] for leg in legs]
                if not underlying or not expiry or any(leg[2]<=0 or leg[3]<=0 or not leg[5] for leg in legs):
                    st.error("Enter underlying, expiry, positive strike/premium and instrument key for every leg.")
                elif len(keys)!=len(set(keys)):
                    st.error("Upstox margin API does not accept duplicate instrument keys in one request.")
                else:
                    try:
                        basket=[{"instrument_key":key,"quantity":int(lots*lot_size),"transaction_type":leg_side,
                                 "product":"D","price":float(premium)}
                                for leg_side,right,strike,premium,lots,key in legs]
                        result=upstox_margin(basket)
                        required=float(result["final_margin"])
                        allowed,alloc,used,remaining,per_trade_cap=margin_allowed("Option Hedging",required)
                        st.session_state["last_margin_result"]=result
                        st.metric("Basket margin before benefit",fmt_money(float(result["required_margin"])))
                        st.metric("Final basket margin after benefit",fmt_money(required))
                        if not allowed:
                            st.error("Hedge blocked. Required basket margin "+fmt_money(required)+", remaining option-hedging allocation "+fmt_money(remaining)+", maximum per-trade margin "+fmt_money(per_trade_cap)+".")
                        else:
                            group_id=uuid4().hex[:12]
                            now=datetime.now(timezone.utc).isoformat()
                            with db() as conn:
                                for leg_side,right,strike,premium,lots,key in legs:
                                    conn.execute("""INSERT INTO positions(created_at,symbol,asset_type,side,instrument,expiry,strike,quantity,entry_price,mark_price,notes,trade_type,strategy_name,hedge_group,option_type,instrument_key,product_code)
                                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                    (now,underlying,"OPTION","LONG" if leg_side=="BUY" else "SHORT","CALL (CE)" if right=="CE" else "PUT (PE)",
                                     expiry,float(strike),int(lots*lot_size),float(premium),float(premium),
                                     hedge_notes+" | "+hedge_name+" | "+leg_side+" "+right,"Option Hedging",hedge_name,group_id,right,key,"D"))
                                conn.execute("INSERT INTO margin_reservations(group_id,trade_type,margin,created_at) VALUES(?,?,?,?)",
                                    (group_id,"Option Hedging",required,now))
                            st.success("Linked hedge created. Upstox final basket margin reserved: "+fmt_money(required)+".")
                            st.rerun()
                    except Exception as exc:
                        st.error("Basket margin check failed; no hedge legs created. "+str(exc))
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
    st.subheader("NSE stock and index watchlist")
    st.caption("Import the NSE equity universe, then organize it by sector and index membership. Data is sourced from the public Upstox instrument master and Nifty Indices constituent CSVs; sector labels are available where the Nifty 500 constituent file provides them.")
    from watchlist_universe import load_nse_universe

    with st.expander("Import complete NSE stock universe", expanded=True):
        if st.button("Load / refresh NSE stock, sector and index lists", type="primary", use_container_width=True):
            with st.spinner("Downloading NSE equity master and index constituent lists..."):
                try:
                    universe, import_notes = load_nse_universe()
                    st.session_state["watchlist_universe"] = universe
                    st.session_state["watchlist_import_notes"] = import_notes
                    st.success(f"Loaded {len(universe):,} NSE equity symbols.")
                except Exception as exc:
                    st.error("Could not load the NSE universe: " + str(exc))
        universe = st.session_state.get("watchlist_universe")
        if universe is not None:
            notes = st.session_state.get("watchlist_import_notes", [])
            if notes:
                st.caption("Source notes: " + " · ".join(notes))
            st.metric("Available NSE equity symbols", f"{len(universe):,}")
            sectors = sorted(x for x in universe["sector"].dropna().unique().tolist() if x)
            index_values = sorted({name for value in universe["indices"].fillna("") for name in str(value).split("|") if name})
            s1, s2 = st.columns(2)
            selected_sectors = s1.multiselect("Filter by sector", sectors, key="watch_import_sectors")
            selected_indices = s2.multiselect("Filter by index", index_values, key="watch_import_indices")
            filtered = universe.copy()
            if selected_sectors:
                filtered = filtered[filtered["sector"].isin(selected_sectors)]
            if selected_indices:
                filtered = filtered[filtered["indices"].apply(lambda value: any(x in str(value).split("|") for x in selected_indices))]
            st.caption(f"{len(filtered):,} symbol(s) match the selected sector/index filters.")
            st.dataframe(filtered[["symbol","sector","indices"]].head(100), use_container_width=True, hide_index=True)
            b1, b2 = st.columns(2)
            if b1.button("Import filtered stocks", disabled=filtered.empty, use_container_width=True):
                with db() as conn:
                    conn.executemany("""INSERT INTO watchlist(symbol,asset_type,sector,indices) VALUES(?,?,?,?)
                        ON CONFLICT(symbol) DO UPDATE SET asset_type=excluded.asset_type,sector=excluded.sector,indices=excluded.indices""",
                        [(r.symbol,"STOCK",r.sector,r.indices) for r in filtered.itertuples(index=False)])
                st.success(f"Imported {len(filtered):,} filtered stocks into the watchlist.")
                st.rerun()
            if b2.button("Import ALL NSE stocks", use_container_width=True):
                with db() as conn:
                    conn.executemany("""INSERT INTO watchlist(symbol,asset_type,sector,indices) VALUES(?,?,?,?)
                        ON CONFLICT(symbol) DO UPDATE SET asset_type=excluded.asset_type,sector=excluded.sector,indices=excluded.indices""",
                        [(r.symbol,"STOCK",r.sector,r.indices) for r in universe.itertuples(index=False)])
                st.success(f"Imported all {len(universe):,} NSE stocks.")
                st.rerun()
            
    st.divider()
    st.markdown("#### Add an instrument manually")
    with st.form("watch_add", clear_on_submit=True):
        x, y, z = st.columns([2,1,2])
        watch_symbol = x.text_input("Symbol", placeholder="e.g. ABB / BANKNIFTY").strip().upper()
        watch_type = y.selectbox("Type", ["STOCK","INDEX"])
        watch_sector = z.text_input("Sector (optional)", placeholder="e.g. Banking")
        add = st.form_submit_button("Add instrument")
        if add and watch_symbol:
            with db() as conn:
                conn.execute("""INSERT INTO watchlist(symbol,asset_type,sector,indices) VALUES(?,?,?,?)
                    ON CONFLICT(symbol) DO UPDATE SET asset_type=excluded.asset_type,sector=excluded.sector""",
                    (watch_symbol,watch_type,watch_sector or "Unclassified",""))
            st.rerun()

    with db() as conn:
        watch = pd.read_sql_query("SELECT * FROM watchlist ORDER BY asset_type,sector,symbol", conn)
    if watch.empty:
        st.info("Load the NSE universe and import all stocks or a selected sector/index.")
    else:
        st.metric("Watchlist instruments", f"{len(watch):,}")
        f1, f2 = st.columns(2)
        sector_filter = f1.selectbox("View sector", ["All sectors"] + sorted(watch["sector"].fillna("Unclassified").unique().tolist()))
        index_filter = f2.selectbox("View index", ["All indices"] + sorted({v for x in watch["indices"].fillna("") for v in str(x).split("|") if v}))
        view = watch.copy()
        if sector_filter != "All sectors":
            view = view[view["sector"].fillna("Unclassified") == sector_filter]
        if index_filter != "All indices":
            view = view[view["indices"].apply(lambda x: index_filter in str(x).split("|"))]
        st.dataframe(view, use_container_width=True, hide_index=True)
        st.download_button("Download watchlist CSV", view.to_csv(index=False).encode("utf-8"), "nse_watchlist.csv", "text/csv")
        remove = st.selectbox("Remove symbol", [""] + watch["symbol"].tolist())
        if st.button("Remove selected", disabled=not remove):
            with db() as conn:
                conn.execute("DELETE FROM watchlist WHERE symbol=?", (remove,))
            st.rerun()

elif page == "ML Learning Lab":
    st.subheader("Machine-learning research and repeated retraining")
    st.caption("Train one instrument or a selected market universe. Each instrument uses the same chronological holdout, 14 classifier families and 6 price-forecast models. Batch training is compute-intensive.")
    from ml_analysis import compare_models, forecast_price_levels
    from watchlist_universe import load_nse_universe
    from scanner_engine import fno_universe

    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS ml_training_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
            horizon INTEGER NOT NULL, last_bar TEXT NOT NULL, trained_at TEXT NOT NULL,
            training_samples INTEGER, holdout_samples INTEGER, best_model TEXT,
            balanced_accuracy REAL, ensemble_probability_up REAL,
            forecast_low REAL, forecast_high REAL)""")
        watch = pd.read_sql_query("SELECT symbol FROM watchlist", conn)

    try:
        master = instrument_master()
        required = {"segment","instrument_type","trading_symbol","instrument_key"}
        if not required.issubset(master.columns):
            raise RuntimeError("Upstox instrument master is missing: " + ", ".join(sorted(required-set(master.columns))))
        eq = master[(master["segment"].astype(str)=="NSE_EQ") & (master["instrument_type"].astype(str).str.upper()=="EQ")].copy()
        eq["symbol"] = eq["trading_symbol"].astype(str).str.strip().str.upper()
        eq = eq[eq["symbol"].ne("")].drop_duplicates("symbol")
        idx = master[(master["segment"].astype(str)=="NSE_INDEX") & (master["instrument_type"].astype(str).str.upper()=="INDEX")].copy()
        idx["symbol"] = idx["trading_symbol"].astype(str).str.strip().str.upper()
        idx = idx[idx["symbol"].ne("")].drop_duplicates("symbol")

        with st.spinner("Loading NSE index constituents and current F&O underlyings..."):
            universe, source_notes = load_nse_universe()
            fno = fno_universe()
        fno_underlying_keys = set(fno["underlying_key"].dropna().astype(str)) if not fno.empty and "underlying_key" in fno.columns else set()
        fno_symbols = set(eq.loc[eq["instrument_key"].astype(str).isin(fno_underlying_keys),"symbol"])
        if not fno_symbols and not fno.empty:
            # Fallback for instrument-master versions where underlying_key is absent.
            fno_symbols = set(fno.get("trading_symbol",pd.Series(dtype=str)).astype(str).str.upper().str.extract(r"^([A-Z0-9&-]+)")[0].dropna())
        members = {name: set() for name in universe["symbol"]}
        for row in universe.itertuples(index=False):
            for name in str(row.indices).split("|"):
                if name:
                    members.setdefault(name, set()).add(str(row.symbol).upper())

        # Index instruments are matched by trading symbol/name; constituent stocks use NSE equity keys.
        idx_names = set(idx["symbol"])
        index_aliases = {
            "NIFTY 50": ["NIFTY 50","NIFTY"],
            "NIFTY BANK": ["NIFTY BANK","BANKNIFTY"],
            "NIFTY MIDCAP 50": ["NIFTY MIDCAP 50"],
            "NIFTY MIDCAP 100": ["NIFTY MIDCAP 100"],
            "NIFTY MIDCAP 150": ["NIFTY MIDCAP 150"],
        }
        c1,c2,c3 = st.columns([2,1,1])
        universe_choice = c1.selectbox("Training universe", [
            "Single instrument","All NSE stocks","NSE F&O stocks","NIFTY Midcap 50 + stocks",
            "NIFTY Midcap 100 + stocks","NIFTY Midcap 150 + stocks",
            "NIFTY 50 + stocks","BANKNIFTY + stocks","Sector trend filtered stocks"
        ], key="ml_universe_choice")
        timeframe = c2.selectbox("Timeframe",["Daily","30-minute"],key="ml_batch_timeframe")
        horizon = c3.number_input("Forecast horizon (bars)",1,10,1,key="ml_batch_horizon")
        auto_retrain = st.toggle("Automatically retrain when a new bar arrives (single instrument only)",value=False,key="ml_batch_auto")
        interval = "day" if timeframe=="Daily" else "30minute"

        if universe_choice == "Single instrument":
            available = pd.concat([eq[["symbol"]],idx[["symbol"]]],ignore_index=True).drop_duplicates().sort_values("symbol")
            symbol = st.selectbox("Stock / index",available["symbol"].tolist(),key="ml_single_symbol")
            selected_symbols = [symbol]
        elif universe_choice == "Sector trend filtered stocks":
            st.markdown("#### Sector trend analyzer")
            st.caption("Measures daily trend breadth for each stock in the selected NSE sector using Close > EMA20 > EMA50 (bullish) or Close < EMA20 < EMA50 (bearish), plus 20-session return. This is a screening filter, not a prediction.")
            sector_names=sorted(x for x in universe["sector"].dropna().astype(str).unique() if x and x!="Unclassified")
            sc1,sc2,sc3=st.columns([2,1,1])
            chosen_sector=sc1.selectbox("Sector",sector_names,key="ml_sector_name")
            trend_filter=sc2.selectbox("Select trend",["All","Bullish","Bearish"],key="ml_sector_trend_filter")
            min_breadth=sc3.slider("Minimum trend breadth (%)",0,100,50,5,key="ml_sector_breadth")
            sector_stocks=universe[universe["sector"]==chosen_sector]["symbol"].astype(str).str.upper().tolist()
            if st.button("Analyze sector trend",type="primary",key="ml_run_sector_trend",use_container_width=True):
                sector_rows=[]; sector_errors=[]
                sector_progress=st.progress(0.0,text="Analyzing daily trend of sector constituents...")
                for n,sec_sym in enumerate(sector_stocks,1):
                    sec_key=key_map.get(sec_sym) if "key_map" in locals() else None
                    if not sec_key:
                        sec_match=eq.loc[eq["symbol"]==sec_sym,"instrument_key"]
                        sec_key=str(sec_match.iloc[0]) if not sec_match.empty else None
                    if not sec_key:
                        sector_errors.append({"symbol":sec_sym,"reason":"No NSE equity instrument key"})
                    else:
                        try:
                            hist=candles(str(sec_key),"day")
                            close=pd.to_numeric(hist["close"],errors="coerce").dropna()
                            if len(close)<55:
                                raise ValueError(f"Only {len(close)} daily candles")
                            ema20=float(close.ewm(span=20,adjust=False).mean().iloc[-1])
                            ema50=float(close.ewm(span=50,adjust=False).mean().iloc[-1])
                            last=float(close.iloc[-1])
                            ret20=float((last/float(close.iloc[-21])-1)*100)
                            trend="BULLISH" if last>ema20>ema50 else "BEARISH" if last<ema20<ema50 else "SIDEWAYS"
                            sector_rows.append({"symbol":sec_sym,"sector":chosen_sector,"close":last,"ema20":ema20,"ema50":ema50,"return_20d_%":ret20,"trend":trend})
                        except Exception as exc:
                            sector_errors.append({"symbol":sec_sym,"reason":str(exc)[:180]})
                    sector_progress.progress(n/max(len(sector_stocks),1),text=f"Analyzed {n}/{len(sector_stocks)} stocks")
                sector_progress.empty()
                scan_df=pd.DataFrame(sector_rows)
                st.session_state["ml_sector_scan"]=scan_df
                st.session_state["ml_sector_scan_errors"]=pd.DataFrame(sector_errors)
                st.session_state["ml_sector_scan_name"]=chosen_sector
            sector_scan=st.session_state.get("ml_sector_scan",pd.DataFrame())
            if not sector_scan.empty and st.session_state.get("ml_sector_scan_name")==chosen_sector:
                bullish=int((sector_scan["trend"]=="BULLISH").sum())
                bearish=int((sector_scan["trend"]=="BEARISH").sum())
                analyzed=len(sector_scan)
                bullish_pct=100*bullish/max(analyzed,1)
                bearish_pct=100*bearish/max(analyzed,1)
                q1,q2,q3,q4=st.columns(4)
                q1.metric("Stocks analyzed",analyzed)
                q2.metric("Bullish breadth",f"{bullish_pct:.1f}%")
                q3.metric("Bearish breadth",f"{bearish_pct:.1f}%")
                q4.metric("Average 20-day return",f"{sector_scan['return_20d_%'].mean():.2f}%")
                st.dataframe(sector_scan.sort_values("return_20d_%",ascending=False),use_container_width=True,hide_index=True)
                if trend_filter=="Bullish":
                    selected_symbols=sector_scan.loc[(sector_scan["trend"]=="BULLISH") & (bullish_pct>=min_breadth),"symbol"].tolist()
                elif trend_filter=="Bearish":
                    selected_symbols=sector_scan.loc[(sector_scan["trend"]=="BEARISH") & (bearish_pct>=min_breadth),"symbol"].tolist()
                else:
                    selected_symbols=sector_scan["symbol"].tolist()
                st.caption(f"{len(selected_symbols)} stock(s) selected for ML training after applying the sector trend and breadth filters.")
                st.download_button("Download sector trend report",sector_scan.to_csv(index=False).encode("utf-8"),"sector_trend_analysis.csv","text/csv")
                sector_errors=st.session_state.get("ml_sector_scan_errors",pd.DataFrame())
                if not sector_errors.empty:
                    with st.expander(f"Sector scan errors ({len(sector_errors)})"):
                        st.dataframe(sector_errors,use_container_width=True,hide_index=True)
            else:
                selected_symbols=[]
                st.info("Click Analyze sector trend to calculate sector breadth and prepare the ML stock list.")
        else:
            if universe_choice == "All NSE stocks":
                selected_symbols = sorted(eq["symbol"].unique())
            elif universe_choice == "NSE F&O stocks":
                selected_symbols = sorted(set(eq["symbol"]) & fno_symbols)
            else:
                index_name = {
                    "NIFTY Midcap 50 + stocks":"NIFTY MIDCAP 50",
                    "NIFTY Midcap 100 + stocks":"NIFTY MIDCAP 100",
                    "NIFTY Midcap 150 + stocks":"NIFTY MIDCAP 150",
                    "NIFTY 50 + stocks":"NIFTY 50",
                    "BANKNIFTY + stocks":"NIFTY BANK",
                }[universe_choice]
                selected_symbols = sorted(members.get(index_name,set()))
                aliases = index_aliases.get(index_name,[])
                selected_symbols += [x for x in aliases if x in idx_names]
            selected_symbols = sorted(set(selected_symbols))
            st.metric("Instruments in selected universe",f"{len(selected_symbols):,}")
            cap = st.selectbox("Maximum instruments to train in this run",[25,50,100,250,"All"],index=1,key="ml_batch_cap")
            if cap != "All":
                selected_symbols = selected_symbols[:int(cap)]
            st.caption(f"This run will train {len(selected_symbols):,} instrument(s). Choose All only if you can allow a long-running batch.")
            if source_notes:
                with st.expander("Universe source diagnostics"):
                    st.write(source_notes)

        st.caption("For index instruments, the app uses the Upstox NSE_INDEX instrument key when available. Constituents are trained using their NSE equity instrument keys.")
        key_map = dict(zip(eq["symbol"],eq["instrument_key"]))
        key_map.update(dict(zip(idx["symbol"],idx["instrument_key"])))
        train_now = st.button("Train / retrain selected universe",type="primary",use_container_width=True,disabled=not selected_symbols)
        if train_now:
            rows=[]; failures=[]
            progress=st.progress(0.0,text="Preparing training batch...")
            status=st.empty()
            for n,sym in enumerate(selected_symbols,1):
                ikey=key_map.get(sym)
                if not ikey:
                    failures.append({"symbol":sym,"reason":"No matching NSE equity/index instrument key."})
                    progress.progress(n/len(selected_symbols),text=f"Skipped {n}/{len(selected_symbols)}")
                    continue
                try:
                    bars=candles(str(ikey),interval)
                    if len(bars)<130:
                        raise ValueError(f"Only {len(bars)} candles; at least 130 required.")
                    cls=compare_models(bars,int(horizon))
                    reg=forecast_price_levels(bars,int(horizon))
                    if "error" in cls or "error" in reg:
                        raise ValueError("Classifier: "+str(cls.get("error","OK"))+" | Regression: "+str(reg.get("error","OK")))
                    ens=cls["models"][0]
                    best=cls["models"][1] if len(cls["models"])>1 else ens
                    fc=reg["ensemble"]
                    with db() as conn:
                        conn.execute("""INSERT INTO ml_training_runs
                            (symbol,timeframe,horizon,last_bar,trained_at,training_samples,holdout_samples,best_model,
                             balanced_accuracy,ensemble_probability_up,forecast_low,forecast_high)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (sym,timeframe,int(horizon),str(bars.iloc[-1]["timestamp"]),datetime.now(timezone.utc).isoformat(),
                             int(cls["training_samples"]),int(cls["holdout_samples"]),best["method"],
                             float(best["balanced_accuracy"]),float(ens["probability_up"]),
                             float(fc["forecast_low"]),float(fc["forecast_high"])))
                    rows.append({"symbol":sym,"direction":ens["direction"],"probability_up":ens["probability_up"],
                        "balanced_accuracy":best["balanced_accuracy"],"best_model":best["method"],
                        "forecast_low":fc["forecast_low"],"forecast_high":fc["forecast_high"],
                        "last_bar":str(bars.iloc[-1]["timestamp"])})
                except Exception as exc:
                    failures.append({"symbol":sym,"reason":str(exc)[:240]})
                progress.progress(n/len(selected_symbols),text=f"Trained {n}/{len(selected_symbols)} instruments...")
                status.caption(f"Successful: {len(rows)} · Failed/skipped: {len(failures)}")
            progress.empty()
            status.empty()
            st.session_state["ml_batch_results"]=pd.DataFrame(rows)
            st.session_state["ml_batch_failures"]=pd.DataFrame(failures)
            st.session_state["ml_batch_scope"]=universe_choice
            st.success(f"Batch complete: {len(rows)} trained, {len(failures)} failed or skipped. No paper trades were created.")
        results=st.session_state.get("ml_batch_results",pd.DataFrame())
        if not results.empty:
            st.markdown("#### Latest batch results")
            st.dataframe(results.sort_values("balanced_accuracy",ascending=False),use_container_width=True,hide_index=True)
            st.download_button("Download batch results CSV",results.to_csv(index=False).encode("utf-8"),"ml_batch_results.csv","text/csv")
        failures=st.session_state.get("ml_batch_failures",pd.DataFrame())
        if not failures.empty:
            with st.expander(f"Training errors / skipped instruments ({len(failures)})"):
                st.dataframe(failures,use_container_width=True,hide_index=True)
        with db() as conn:
            history=pd.read_sql_query("SELECT * FROM ml_training_runs ORDER BY id DESC LIMIT 100",conn)
        st.markdown("#### Persistent retraining history")
        if history.empty:
            st.info("No model training runs recorded yet.")
        else:
            st.dataframe(history,use_container_width=True,hide_index=True)
    except Exception as exc:
        st.error("Could not load the ML training universe: "+str(exc))
    st.warning("This is repeated batch fitting when you run it, not online learning. Batch runs can be lengthy and API-rate-limited. Retraining does not guarantee higher precision; compare later unseen results after costs and slippage. All outputs are research estimates; no broker orders or automatic paper trades are created.")
    st.markdown("#### Historical backtest outcomes available for ML research")
    with db() as conn:
        journal_exists=conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='historical_ml_journal'").fetchone()
        if journal_exists:
            journal=pd.read_sql_query("SELECT * FROM historical_ml_journal ORDER BY id DESC LIMIT 500",conn)
        else:
            journal=pd.DataFrame()
    if journal.empty:
        st.info("No historical backtest outcomes recorded yet. Run Historical Backtest first.")
    else:
        st.metric("Stored labelled outcomes (latest 500 shown)",len(journal))
        st.dataframe(journal,use_container_width=True,hide_index=True)
        st.download_button("Download ML outcome journal CSV",journal.to_csv(index=False).encode("utf-8"),"historical_ml_outcomes.csv","text/csv")


elif page == "Analysis Lab":
    st.subheader("Automatic NSE F&O Scanner")
    st.caption("Universe: all current NSE F&O underlyings · Refresh: every 5 minutes · Execution: paper only")
    if not token_value():
        st.error("Configure UPSTOX_ACCESS_TOKEN in Streamlit Secrets before starting the scanner.")
        st.code('UPSTOX_ACCESS_TOKEN = "your_token_here"', language="toml")
    else:
        if AUTO_REFRESH_AVAILABLE:
            st_autorefresh(interval=300000, key="fno_scanner_refresh")
            st.info("Opening this page starts a fresh scan. The page refreshes every five minutes while it remains open.")
        else:
            st.warning("The auto-refresh package has not loaded. The scanner will still run when opened or when you click Run full scan now. Restart/redeploy the app to install streamlit-autorefresh from requirements.txt.")
        c1, c2, c3 = st.columns(3)
        with c1:
            risk_pct = st.number_input("Risk per trade (%)", 0.1, 2.0, 0.5, 0.1, key="scanner_risk")
        with c2:
            max_open = st.number_input("Maximum scanner positions", 1, 20, 5, 1, key="scanner_max_open")
        with c3:
            min_score = st.number_input("Minimum confluence score", 50, 98, 74, 1, key="scanner_min_score")
        auto_paper = st.toggle("Automatically create qualifying paper trades", value=True, key="scanner_auto_paper")
        st.caption("Position size is calculated from virtual equity × risk percentage ÷ stop distance, rounded down to the instrument lot size. Upstox margin is checked before a paper position is recorded.")
        scan_key = "fno_scan_last_results"
        last_run = st.session_state.get("scanner_last_run")
        elapsed = 10**9 if not last_run else (datetime.now(timezone.utc) - datetime.fromisoformat(last_run)).total_seconds()
        should_scan = scan_key not in st.session_state or elapsed >= 300
        if st.button("Run full scan now", type="primary", use_container_width=True):
            should_scan = True
        if should_scan:
            progress = st.progress(0.0, text="Loading Upstox instrument master and scanning all F&O underlyings...")
            status = st.empty()
            try:
                signals, errors, universe_count = scan_universe(
                    lambda fraction, done, total: (progress.progress(fraction, text=f"Analysing {done:,} of {total:,} instruments..."), status.caption(f"Processed {done:,}/{total:,}"))
                )
                st.session_state[scan_key] = signals
                st.session_state["fno_scan_errors"] = errors
                st.session_state["fno_scan_total"] = universe_count
                st.session_state["scanner_last_run"] = datetime.now(timezone.utc).isoformat()
                progress.empty()
                status.empty()
            except Exception as exc:
                progress.empty()
                st.error("Scanner could not complete: " + str(exc))
                signals = pd.DataFrame()
        signals = st.session_state.get(scan_key, pd.DataFrame())
        errors = st.session_state.get("fno_scan_errors", pd.DataFrame())
        if not signals.empty:
            st.caption("Last scan: " + str(st.session_state.get("scanner_last_run")) + " · Universe size: " + str(st.session_state.get("fno_scan_total", len(signals))))
            st.metric("Valid market-data candidates", len(signals))
            intraday = signals[signals["score"] >= min_score].sort_values("score", ascending=False).copy()
            swing = signals[(signals["daily"] == signals["4h"]) & (signals["score"] >= min_score)].sort_values("score", ascending=False).copy()
            tab1, tab2, tab3, tab4 = st.tabs(["Intraday candidates", "Swing candidates", "Options", "Rejected / diagnostics"])
            columns = ["symbol","side","entry","stop","target","score","structure_direction","structure_score","smc_bos","liquidity_sweep","elliott_context","harmonic_patterns","demand_zone","supply_zone","daily","4h","1h","15m","5m","breakout"]
            with tab1:
                st.caption("Intraday candidates combine three-year cached daily supply/demand structure, SMC BOS/liquidity sweeps, harmonic and Elliott swing context with current 30m/1h/15m/5m confirmation.")
                st.dataframe(intraday[[c for c in columns if c in intraday.columns]].head(30), use_container_width=True, hide_index=True)
            with tab2:
                st.caption("Swing candidates require daily and 30m trend agreement. Three-year daily supply/demand and market-structure context is included; the current trigger still references the latest 5m aggregate, so treat it as a candidate rather than a completed swing strategy.")
                st.dataframe(swing[[c for c in columns if c in swing.columns]].head(30), use_container_width=True, hide_index=True)
            with tab3:
                st.warning("Options are not auto-selected or traded in this scanner release. The option-chain/Greeks feed and expiry/contract validation must be connected before the app can responsibly select CE/PE contracts. No option prices or Greeks are estimated.")
                st.write("The scanner currently evaluates F&O underlying futures for directional candidates. Options signals remain disabled rather than using fabricated premiums, IV, OI or Greeks.")
            with tab4:
                st.write("Candidates rejected because required candle history or ATR was unavailable.")
                if errors.empty:
                    st.success("No scanner data errors reported.")
                else:
                    st.dataframe(errors, use_container_width=True, hide_index=True)
            if auto_paper:
                st.markdown("#### Risk-sized paper execution")
                open_now = load_positions("OPEN")
                created = 0
                rejected = []
                risk_cash = equity * risk_pct / 100.0
                existing_symbols = set(open_now["symbol"].astype(str)) if not open_now.empty else set()
                candidates = pd.concat([intraday.assign(_type="Intraday"), swing.assign(_type="Swing")]).drop_duplicates("symbol").sort_values("score", ascending=False)
                for _, sig in candidates.iterrows():
                    if created >= int(max_open):
                        break
                    symbol = str(sig["symbol"])
                    if symbol in existing_symbols:
                        continue
                    lot = max(1, int(sig["lot_size"]))
                    risk_per_unit = abs(float(sig["entry"]) - float(sig["stop"]))
                    qty_units = int(risk_cash / risk_per_unit) if risk_per_unit > 0 else 0
                    qty = (qty_units // lot) * lot
                    if qty < lot:
                        rejected.append({"symbol":symbol,"reason":"Risk budget is below one lot."})
                        continue
                    trade_type = str(sig["_type"])
                    product = "I" if trade_type == "Intraday" else "D"
                    try:
                        margin_result = upstox_margin([{"instrument_key":str(sig["instrument_key"]),"quantity":qty,
                            "transaction_type":"BUY" if sig["side"]=="LONG" else "SELL","product":product,"price":float(sig["entry"])}])
                        required = float(margin_result["final_margin"])
                        allowed, alloc, used, remaining, cap = margin_allowed(trade_type, required)
                        if not allowed:
                            rejected.append({"symbol":symbol,"reason":f"Margin {fmt_money(required)} exceeds allocation/cap."})
                            continue
                        group_id = uuid4().hex[:12]
                        now = datetime.now(timezone.utc).isoformat()
                        with db() as conn:
                            conn.execute("""INSERT INTO positions(created_at,symbol,asset_type,side,instrument,quantity,entry_price,mark_price,stop_loss,target,notes,trade_type,hedge_group,instrument_key,product_code)
                                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                (now,symbol,"FUTURE",str(sig["side"]),"FUTURES",qty,float(sig["entry"]),float(sig["entry"]),
                                 float(sig["stop"]),float(sig["target"]),f"Auto scanner paper | score={sig['score']:.0f} | MTF={sig['daily']}/{sig['4h']}/{sig['1h']}/{sig['15m']}/{sig['5m']}",
                                 trade_type,group_id,str(sig["instrument_key"]),product))
                            conn.execute("INSERT INTO margin_reservations(group_id,trade_type,margin,created_at) VALUES(?,?,?,?)",
                                (group_id,trade_type,required,now))
                        existing_symbols.add(symbol)
                        created += 1
                    except Exception as exc:
                        rejected.append({"symbol":symbol,"reason":str(exc)[:220]})
                st.success(f"Created {created} paper position(s). No broker orders were sent.")
                if rejected:
                    st.dataframe(pd.DataFrame(rejected), use_container_width=True, hide_index=True)
                if created:
                    st.rerun()
        else:
            st.info("No completed scan results yet. Run the scanner to retrieve current market data.")
        st.markdown("#### Open scanner positions")
        scanner_open = load_positions("OPEN")
        if not scanner_open.empty:
            scanner_open = scanner_open[scanner_open["notes"].fillna("").str.contains("Auto scanner paper", case=False)]
            if not scanner_open.empty:
                st.dataframe(scanner_open[["symbol","side","quantity","entry_price","mark_price","stop_loss","target","trade_type","created_at"]], use_container_width=True, hide_index=True)
        st.caption("A five-minute Streamlit refresh is active only while this page is open in a live browser session. It is not an always-on server worker. Stop/target auto-exits require a live quote monitor, which is not yet enabled here.")

elif page == "Auto Paper Trading":
    st.subheader("Automated paper execution")
    st.warning("PAPER ONLY — this module never sends orders to Upstox. The current repository does not yet contain the v3.5.9 signal engines, so signals must be entered here until those modules are added.")
    st.caption("This page sizes and opens virtual positions from a validated signal, then checks stop-loss/target whenever you refresh a mark price.")
    c1, c2, c3 = st.columns(3)
    with c1:
        risk_pct = st.number_input("Risk per trade (%)", min_value=0.1, max_value=2.0, value=0.5, step=0.1)
    with c2:
        max_position_pct = st.number_input("Maximum position value (%)", min_value=1.0, max_value=30.0, value=10.0, step=1.0)
    with c3:
        min_score = st.number_input("Minimum confluence score", min_value=0.0, max_value=100.0, value=65.0, step=5.0)
    st.markdown("#### Signal intake")
    with st.form("auto_signal_form", clear_on_submit=True):
        a, b, c = st.columns(3)
        sig_symbol = a.text_input("Symbol", placeholder="RELIANCE / NIFTY").strip().upper()
        sig_side = b.selectbox("Direction", ["BULLISH", "BEARISH"])
        sig_score = c.number_input("Confluence score", min_value=0.0, max_value=100.0, value=70.0, step=1.0)
        d, e, f = st.columns(3)
        sig_entry = d.number_input("Entry price", min_value=0.0, value=0.0, step=0.05)
        sig_sl = e.number_input("Stop-loss", min_value=0.0, value=0.0, step=0.05)
        sig_tp = f.number_input("Target", min_value=0.0, value=0.0, step=0.05)
        sig_qty_mult = st.number_input("Contract / lot multiplier", min_value=1, value=1, step=1)
        process_signal = st.form_submit_button("Validate and open paper position", type="primary", use_container_width=True)
    if process_signal:
        valid = bool(sig_symbol and sig_entry > 0 and sig_sl > 0 and sig_tp > 0)
        valid = valid and ((sig_side == "BULLISH" and sig_sl < sig_entry < sig_tp) or (sig_side == "BEARISH" and sig_tp < sig_entry < sig_sl))
        if not valid:
            st.error("Invalid signal. Check symbol and ensure bullish: SL < entry < target, bearish: target < entry < SL.")
        elif sig_score < min_score:
            st.info(f"Signal rejected: score {sig_score:.1f} is below the configured threshold {min_score:.1f}.")
        else:
            risk_cash = capital * risk_pct / 100.0
            qty_by_risk = risk_cash / (abs(sig_entry - sig_sl) * sig_qty_mult)
            qty_by_cap = (capital * max_position_pct / 100.0) / (sig_entry * sig_qty_mult)
            qty = int(max(0, min(qty_by_risk, qty_by_cap)))
            if qty < 1:
                st.error("Calculated quantity is below one unit. Increase virtual capital or adjust risk/levels.")
            else:
                with db() as conn:
                    duplicate = conn.execute("SELECT id FROM positions WHERE symbol=? AND status='OPEN'", (sig_symbol,)).fetchone()
                    if duplicate:
                        st.error(f"{sig_symbol} already has an open paper position. Close it before opening another.")
                    else:
                        now = datetime.now(timezone.utc).isoformat()
                        conn.execute("""INSERT INTO positions(created_at,symbol,asset_type,side,instrument,quantity,
                        entry_price,mark_price,stop_loss,target,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (now,sig_symbol,"EQUITY" if sig_symbol not in {"NIFTY","BANKNIFTY","FINNIFTY","MIDCPNIFTY"} else "INDEX",
                         "LONG" if sig_side=="BULLISH" else "SHORT","CASH",qty,sig_entry,sig_entry,sig_sl,sig_tp,
                         f"Auto paper signal | score={sig_score:.1f} | multiplier={sig_qty_mult}"))
                st.success(f"Opened simulated {sig_side} position: {qty} units of {sig_symbol}.")
                st.rerun()
    st.markdown("#### Auto-exit monitor")
    active = load_positions("OPEN")
    if active.empty:
        st.info("No open positions to monitor.")
    else:
        st.dataframe(active[["id","symbol","side","quantity","entry_price","mark_price","stop_loss","target"]], use_container_width=True, hide_index=True)
        for _, pos in active.iterrows():
            with st.form(f"auto_mark_{int(pos['id'])}"):
                q1, q2 = st.columns([2,1])
                mark = q1.number_input(f"Latest reference price · {pos['symbol']}", min_value=0.0,
                    value=float(pos["mark_price"]), step=0.05, key=f"auto_mark_val_{pos['id']}")
                submit_mark = q2.form_submit_button("Update & check exits")
                if submit_mark and mark > 0:
                    stop_hit = pos["stop_loss"] is not None and ((pos["side"]=="LONG" and mark<=float(pos["stop_loss"])) or (pos["side"]=="SHORT" and mark>=float(pos["stop_loss"])))
                    target_hit = pos["target"] is not None and ((pos["side"]=="LONG" and mark>=float(pos["target"])) or (pos["side"]=="SHORT" and mark<=float(pos["target"])))
                    with db() as conn:
                        if stop_hit or target_hit:
                            conn.execute("UPDATE positions SET mark_price=?,status='CLOSED',exit_price=?,closed_at=? WHERE id=?",
                                (mark,mark,datetime.now(timezone.utc).isoformat(),int(pos["id"])))
                        else:
                            conn.execute("UPDATE positions SET mark_price=? WHERE id=?",(mark,int(pos["id"])))
                    if stop_hit: st.error(f"{pos['symbol']}: simulated stop-loss exit triggered.")
                    elif target_hit: st.success(f"{pos['symbol']}: simulated target exit triggered.")
                    st.rerun()
    st.caption("This is not continuous background monitoring. Refresh/check marks during your session; for unattended automation, a persistent worker and reliable market-data feed are still required.")

elif page == "Settings":
    st.subheader("Paper portfolio settings")
    new_capital = st.number_input("Virtual starting capital (₹)", min_value=1000.0, value=capital, step=10000.0)
    if st.button("Save starting capital", type="primary"):
        set_setting("starting_capital", str(new_capital))
        st.success("Starting capital saved.")
        st.rerun()
    st.divider()
    st.markdown("#### Virtual margin allocation by trade type")
    st.caption("Set separate virtual margin budgets. New paper trades are accepted only when the Upstox margin estimate fits the remaining allocation.")
    for trade_label, setting_key, default_alloc in [("Intraday","allocation_intraday",250000),("Swing","allocation_swing",250000),("Option Hedging","allocation_option_hedging",500000)]:
        current_alloc = float(setting(setting_key, str(default_alloc)))
        alloc = st.number_input(trade_label + " allocation (₹)", min_value=0.0, value=current_alloc, step=10000.0, key="ui_" + setting_key)
        used = margin_reserved(trade_label)
        per_trade_key = "per_trade_" + trade_label.lower().replace(" ", "_")
        per_defaults = {"Intraday":100000,"Swing":150000,"Option Hedging":250000}
        per_trade_cap = st.number_input(trade_label + " maximum margin per trade (₹)", min_value=0.0,
            value=float(setting(per_trade_key,str(per_defaults[trade_label]))), step=5000.0, key="ui_" + per_trade_key)
        st.caption("Reserved: " + fmt_money(used) + " | Remaining category budget: " + fmt_money(max(0, alloc-used)))
        if st.button("Save " + trade_label + " allocation", key="save_" + setting_key):
            set_setting(setting_key, str(alloc))
            set_setting(per_trade_key, str(per_trade_cap))
            st.success(trade_label + " allocation and per-trade cap saved.")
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
