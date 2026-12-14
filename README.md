# Confluence Paper Trader

A Streamlit-based **paper trading** workspace for NSE F&O stocks and indices. It keeps simulated orders and positions in a local SQLite database. It does not place broker orders.

## Current features

- Paper portfolio with configurable virtual capital
- Simulated equity, futures and options positions
- Manual paper entries and mark-to-market updates
- Stop-loss and target fields with simulated exit checks
- Trade ledger, closed-trade P&L and CSV export
- Instrument watchlist
- **Trade options:** Intraday, Swing and multi-leg Option Hedging (2–4 legs)
- Option hedge templates: Bull Call Spread, Bear Put Spread, Bear Call Spread, Bull Put Spread, Long Straddle, Long Strangle, Iron Condor, Protective Put and Custom Multi-leg
- Linked hedge-group IDs, per-leg CE/PE, strike, expiry, BUY/SELL, premium and lot-size entry
- **Auto Paper Trading page** with signal validation, confluence-score threshold, risk-based quantity sizing, maximum position-value cap and duplicate-open-position prevention
- Simulated stop-loss/target exit checks when a new reference price is submitted

## Important integration status

The repository currently contains the original starter application plus the Auto Paper Trading page. The uploaded Confluence Analyzer v3.5.9 source modules (such as `advanced_analysis.py`, `fno_scanner.py`, `greeks.py`, `mtf_charts.py` and related modules) are **not yet present in this repository**. Therefore, the Auto Paper Trading page currently accepts a validated signal manually; it is not yet connected to live SMC/Elliott/MTF/options recommendations.

Intraday and Swing positions can be recorded with their own trade-type labels. Option hedges are stored as linked option legs; each leg's premium is marked separately. Combined strategy payoff, margin, Greeks and automatic multi-leg exit coordination are not yet implemented.

The current auto-exit monitor is event-driven by a submitted reference price. It is not a continuously running background service or a live quote feed.

## Run locally

```bash
python -m venv .venv
# Windows:
.venv\\Scripts\\activate
# macOS/Linux:
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## Deploy on Streamlit Community Cloud

1. Select this repository and branch `main`.
2. Set the main file path to `app.py`.
3. Add any future market-data credentials under App settings → Secrets. Never commit tokens.
4. Deploy.

## Persistence note

The app uses SQLite at `data/paper_trader.db`. Local runs persist across restarts. Streamlit Community Cloud storage may be ephemeral; use managed PostgreSQL/Supabase for reliable hosted history.

## Safety

**Paper trading only.** No real-money broker order placement is implemented. Simulated fills do not model actual liquidity, slippage, margin, lot-size rules or exchange charges. Validate all strategy logic before relying on its paper results.
