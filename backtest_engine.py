"""Chronological historical replay for paper-strategy research.

Uses 30-minute OHLCV candles, next-bar-open entries, conservative stop-first
handling when both stop and target are touched in one candle. No live orders.
"""
from __future__ import annotations

from datetime import date, timedelta
import pandas as pd
import numpy as np

from history_store import load_history


def _indicators(frame: pd.DataFrame) -> pd.DataFrame:
    d = frame.copy().sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
    for col in ["open", "high", "low", "close", "volume"]:
        if col in d:
            d[col] = pd.to_numeric(d[col], errors="coerce")
    d = d.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
    d["ema20"] = d.close.ewm(span=20, adjust=False).mean()
    d["ema50"] = d.close.ewm(span=50, adjust=False).mean()
    prev = d.close.shift(1)
    tr = pd.concat([(d.high-d.low), (d.high-prev).abs(), (d.low-prev).abs()], axis=1).max(axis=1)
    d["atr14"] = tr.rolling(14).mean()
    d["prior_high"] = d.high.shift(1).rolling(20).max()
    d["prior_low"] = d.low.shift(1).rolling(20).min()
    return d


def replay(instrument_key: str, symbol: str, module: str, days: int = 60,
           risk_reward: float = 2.0, min_bars: int = 100) -> dict:
    """Replay a single underlying. Intraday/Swing are simulated; option hedging is a signal-only proxy."""
    days = max(30, min(int(days), 60))
    # A short initial cache request avoids downloading years of 30-minute candles.
    raw = load_history(instrument_key, "30minute", years=days / 365.0, refresh=True)
    if raw.empty:
        return {"error": "No historical 30-minute candles were returned by Upstox."}
    cutoff = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None) - pd.Timedelta(days=days)
    raw = raw[pd.to_datetime(raw.timestamp).dt.tz_localize(None) >= cutoff].copy()
    d = _indicators(raw)
    if len(d) < min_bars:
        return {"error": f"Only {len(d)} bars in the selected period; at least {min_bars} are needed."}
    if module == "Option Hedging":
        # No historical option premiums/Greeks are present, so only underlying setup candidates.
        candidates = []
        for i in range(60, len(d)-1):
            r = d.iloc[i]
            if pd.isna(r.atr14) or pd.isna(r.prior_high) or pd.isna(r.prior_low):
                continue
            side = "LONG" if r.close > r.prior_high and r.ema20 > r.ema50 else "SHORT" if r.close < r.prior_low and r.ema20 < r.ema50 else None
            if side:
                candidates.append({"timestamp": str(d.iloc[i+1].timestamp), "symbol": symbol,
                                   "underlying_direction": side, "underlying_reference": float(d.iloc[i+1].open),
                                   "note": "Underlying signal only; option legs/P&L not simulated."})
        return {"module": module, "bars": len(d), "trades": pd.DataFrame(), "signals": pd.DataFrame(candidates),
                "data_start": str(d.timestamp.iloc[0]), "data_end": str(d.timestamp.iloc[-1]),
                "note": "Option historical premiums and Greeks are unavailable; no option P&L or win rate is calculated."}

    trades = []
    i = 60
    max_hold = 13 if module == "Intraday" else 26
    while i < len(d)-2:
        r = d.iloc[i]
        if pd.isna(r.atr14) or pd.isna(r.prior_high) or pd.isna(r.prior_low) or r.atr14 <= 0:
            i += 1
            continue
        side = "LONG" if r.close > r.prior_high and r.ema20 > r.ema50 else "SHORT" if r.close < r.prior_low and r.ema20 < r.ema50 else None
        if side is None:
            i += 1
            continue
        entry_i = i + 1
        entry_bar = d.iloc[entry_i]
        entry = float(entry_bar.open)
        atr = float(r.atr14)
        stop = entry - 1.5*atr if side == "LONG" else entry + 1.5*atr
        target = entry + risk_reward*1.5*atr if side == "LONG" else entry - risk_reward*1.5*atr
        exit_i = min(len(d)-1, entry_i + max_hold)
        reason = "TIME_EXIT"
        exit_price = float(d.iloc[exit_i].close)
        for j in range(entry_i, exit_i+1):
            bar = d.iloc[j]
            # Intraday module is closed at the end of the entry date/session.
            if module == "Intraday" and pd.Timestamp(bar.timestamp).date() != pd.Timestamp(entry_bar.timestamp).date():
                exit_i = j-1
                if exit_i >= entry_i:
                    exit_price = float(d.iloc[exit_i].close)
                reason = "SESSION_END"
                break
            stop_hit = bar.low <= stop if side == "LONG" else bar.high >= stop
            target_hit = bar.high >= target if side == "LONG" else bar.low <= target
            if stop_hit:
                exit_i, exit_price, reason = j, stop, "STOP"
                break
            if target_hit:
                exit_i, exit_price, reason = j, target, "TARGET"
                break
        pnl_points = (exit_price-entry) * (1 if side == "LONG" else -1)
        trades.append({"symbol": symbol, "module": module, "side": side,
                       "signal_time": str(r.timestamp), "entry_time": str(entry_bar.timestamp),
                       "exit_time": str(d.iloc[exit_i].timestamp), "entry": entry,
                       "stop": stop, "target": target, "exit": exit_price,
                       "exit_reason": reason, "pnl_points": pnl_points,
                       "return_pct": pnl_points/entry*100 if entry else 0,
                       "bars_held": exit_i-entry_i,
                       "ema20": float(r.ema20), "ema50": float(r.ema50),
                       "atr14": atr, "breakout_level": float(r.prior_high if side=="LONG" else r.prior_low)})
        i = exit_i + 1
    t = pd.DataFrame(trades)
    if not t.empty:
        t["cumulative_points"] = t.pnl_points.cumsum()
    return {"module": module, "bars": len(d), "trades": t, "signals": pd.DataFrame(),
            "data_start": str(d.timestamp.iloc[0]), "data_end": str(d.timestamp.iloc[-1]),
            "note": "30-minute OHLCV breakout/EMA baseline replay. This is not a tick-accurate execution simulation."}


def metrics(trades: pd.DataFrame) -> dict:
    if trades.empty:
        return {"count": 0, "win_rate": 0.0, "net_points": 0.0, "profit_factor": 0.0, "max_drawdown": 0.0}
    wins = trades.loc[trades.pnl_points > 0, "pnl_points"]
    losses = trades.loc[trades.pnl_points < 0, "pnl_points"]
    curve = trades.pnl_points.cumsum()
    dd = curve - curve.cummax()
    gross_loss = abs(float(losses.sum()))
    return {"count": len(trades), "win_rate": float((trades.pnl_points > 0).mean()*100),
            "net_points": float(trades.pnl_points.sum()),
            "profit_factor": float(wins.sum()/gross_loss) if gross_loss else float("inf") if len(wins) else 0.0,
            "max_drawdown": float(dd.min())}
