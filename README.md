# Supply/Demand Paper Trader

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
- Upstox `POST /v2/charges/margin` checks for single trades and complete option baskets (up to 20 legs)
- Displays required margin and final margin after Upstox basket benefit
- Editable virtual margin pools for Intraday, Swing and Option Hedging, plus a separate maximum margin cap per trade
- Blocks new paper entries when Upstox margin exceeds the remaining strategy allocation or per-trade cap
- **Auto Paper Trading page** with signal validation, Supply/Demand overlap-strength threshold, risk-based quantity sizing, maximum position-value cap and duplicate-open-position prevention
- Simulated stop-loss/target exit checks when a new reference price is submitted

## Important integration status

The repository includes an Upstox-powered F&O scanner module (`scanner_engine.py`) and an Analysis Lab page that scans the current NSE F&O futures universe when opened and refreshes its scan every five minutes while the page remains open. It uses Upstox's instrument master for the NSE F&O universe, Yahoo Finance for 5-year daily and up to 730-day 1-hour history, and derives 4-hour candles from the 1-hour series; current-session 1-minute candles remain on the Upstox path and are aggregated into 5-minute entry-confirmation candles. It can size and create paper futures positions using a configurable risk percentage and Upstox margin validation. This is a preliminary technical scanner, not the original Confluence Analyzer v3.5.9 engine: Elliott Wave, SMC event detection and options-chain/Greeks-based selection are not yet implemented. Options auto-selection is explicitly disabled until live option-chain and Greeks data are connected.

Intraday and Swing positions can be recorded with their own trade-type labels. Option hedges are stored as linked option legs; each leg's premium is marked separately. Combined strategy payoff, margin, Greeks and automatic multi-leg exit coordination are not yet implemented.

Margin checks require an exact Upstox `instrument_key` for every instrument and a valid `UPSTOX_ACCESS_TOKEN` in `.env` or Streamlit Secrets. The app sends only the margin-calculation request; it does not place, modify or cancel broker orders. The Upstox API supports up to 20 instruments per margin request and requires quantities to be valid multiples of the instrument lot size.

The scanner's five-minute refresh is browser-session dependent; closing the page stops scanning. Automatic live-quote exit monitoring and a persistent background worker are not yet implemented. Scanner-created positions are paper only.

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

## Machine-learning research and repeated retraining

The **ML Learning Lab** restores the supplied Confluence Analyzer model families:
14 direction classifiers (including Logistic Regression, KNN, RBF-SVM, Decision Tree, Random Forest, Extra Trees, Gradient Boosting, Histogram Gradient Boosting, AdaBoost, Gaussian Naive Bayes, LDA, QDA, MLP and SGD Modified Huber) and six high/low regressors (Random Forest, Extra Trees, Gradient Boosting, Histogram Gradient Boosting, Ridge and KNN).

The classifier reports a robust median-probability ensemble and out-of-sample metrics. The regression ensemble reports high/low forecasts, MAE/RMSE and error-based stop buffers. Validation is chronological with a purged forecast-horizon gap; samples are not shuffled.

When **Automatically retrain when a new bar arrives** is enabled, the page checks for new daily or 30-minute candles every five minutes while it remains open. On a new bar, models are retrained using the expanded historical dataset and a run summary is saved to SQLite. This is repeated batch retraining, not online/streaming learning. It does not guarantee better precision: monitor later out-of-sample performance and account for transaction costs, slippage and regime changes. No ML forecast directly places an order.


## Multi-timeframe Supply/Demand overlap strategy

The active Analysis Lab scanner and automatic paper-entry selector use only the Supply/Demand engine in `supply_demand_engine.py`. Harmonic patterns, PRZ calculations, EMA alignment, SMC/BOS, liquidity sweeps and Elliott Wave are not part of this signal path.

- Daily: detect major supply and demand zones using base-to-impulse price action.
- 4H: detect intermediate zones and retain only price bands that overlap a same-side Daily zone.
- 1H: use the latest completed hourly candle for rejection confirmation inside the Daily/4H overlap. An unfinished hourly candle is not used.
- BUY: Daily demand overlaps 4H demand, followed by bullish 1H rejection.
- SELL: Daily supply overlaps 4H supply, followed by bearish 1H rejection.
- Stop: beyond the outer edge of the overlap plus a buffer based on Daily ATR.
- Target: fixed at 3R. No entry is marked confirmed without a valid 1H rejection and positive risk distance.
- No Daily/4H overlap means no setup; overlap without 1H rejection remains WATCH only.

Yahoo Finance supplies 5-year Daily and up to 730-day 1H history; 4H candles are resampled locally from 1H data. Actual Yahoo intraday availability can vary. The current scanner universe is still NSE F&O futures underlyings, not the full NSE cash-equity universe. Scanner refresh is browser-session dependent and the scanner-created trades are paper only.

### Validation status and remaining work

These changes have been committed to the `harmonic-prz-replacement` branch. The app has not been executed in a live Streamlit environment in this session, so runtime, data-provider and strategy-output validation remain outstanding. The Historical Backtest page still uses its older 30-minute EMA/breakout baseline and must be migrated separately before its results can be considered tests of the Supply/Demand strategy. ML Learning Lab is a separate research feature and does not drive scanner entries.
