# Confluence Paper Trader

A Streamlit-based **paper trading** workspace for NSE F&O stocks and indices. It keeps simulated orders and positions in a local SQLite database. It does not place broker orders.

## Current foundation

- Paper portfolio with configurable virtual capital
- Simulated equity, futures and options positions
- Market/limit-style paper entries with manual reference price
- Stop-loss and target fields for each simulated position
- Open-position mark-to-market updates using entered/updated prices
- Trade ledger, closed-trade P&L and CSV export
- Instrument watchlist for stocks and indices
- Analysis workspace reserved for Elliott Wave, Smart Money Concepts, MTF and option-chain confluence modules
- No fabricated market quotes or Greeks: live-data fields remain unavailable until a data provider is configured

## Run locally

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## Deploy on Streamlit Community Cloud

1. Push this repository to GitHub.
2. In Streamlit Community Cloud, create an app from this repository.
3. Set the main file path to `app.py`.
4. Add credentials under App settings → Secrets if/when a market-data adapter is enabled. Never commit tokens.
5. Deploy.

## Persistence note

The starter uses SQLite at `data/paper_trader.db`. Local runs persist across restarts. Streamlit Community Cloud's local filesystem may be ephemeral across app redeployments/restarts; use a managed database (for example PostgreSQL/Supabase) before relying on long-term hosted trade history.

## Safety

This is a simulation and research tool. It does not submit real orders. Paper fills are simulated from the reference prices entered by the user and may not reflect executable market prices, liquidity, slippage or actual exchange charges.
