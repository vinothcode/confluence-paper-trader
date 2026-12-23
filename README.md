# Harmonic PRZ Paper Trader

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
- **Auto Paper Trading page** with signal validation, Harmonic PRZ score threshold, risk-based quantity sizing, maximum position-value cap and duplicate-open-position prevention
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


## Harmonic PRZ + supply/demand strategy (replacement)

The former SMC / Elliott / indicator-confluence scoring engine has been replaced as the primary signal generator by a dedicated Harmonic PRZ + Supply/Demand strategy in `confluence_engine.py` (the module filename is retained for compatibility with existing imports).

- Harmonic patterns: Gartley, Bat, Alternate Bat, Butterfly, Crab, Deep Crab, 5-0 and AB=CD. Reciprocal AB=CD is used as part of 5-0 completion projection.
- PRZ construction: XA retracement/extension, BC projection and AB=CD completion cluster.
- Supply/demand: base-to-impulse zones, zone freshness, impulse strength and overlap.
- Entry confirmation: latest 5-minute candle must intersect the PRZ and reject in the expected direction.
- Risk: stop beyond the farther PRZ/zone boundary with an ATR/price buffer; target is fixed at 3R.
- Scanner output distinguishes confirmed entries from watchlist setups. Only confirmed entries passing the minimum PRZ score are eligible for automatic paper positions.
- Old SMC BOS, liquidity-sweep, Elliott-sequence and EMA-alignment confluence scores are no longer used to choose direction.

The current Analysis Lab still scans the repository's existing NSE F&O futures-underlying universe. Extending the universe to all NSE cash equities is a separate universe/data integration task. The current implementation is a research prototype: pattern tolerance, pivot confirmation delay, zone rules and entry confirmation need chart review and out-of-sample testing. It does not guarantee reversals.

### Historical data policy
Yahoo Finance is now the source for the scanner's structural timeframes: daily OHLCV (requested over five years), 1-hour OHLCV (Yahoo's intraday retention is limited, requested over 730 days), and 4-hour OHLCV resampled from the 1-hour bars. Yahoo Finance does not provide a dependable native 4-hour interval for this workflow, so 4-hour candles are built locally using an NSE-session-aligned 09:15 IST anchor. Current-session 1-minute data remains sourced from Upstox and is aggregated into 5-minute candles for PRZ rejection confirmation.

The cache is local SQLite. On Streamlit hosting with ephemeral storage it may be lost on restart/redeploy; use persistent disk or managed database storage for durable history. Initial history download can take several API requests per instrument. Upstox V3 imposes timeframe-specific retrieval windows, so intraday history must be fetched in smaller chunks if enabled.

**Signal limitations:** zone identification, BOS, sweeps, harmonic ratios and Elliott context are algorithmic approximations. They need chart-by-chart validation and backtesting before being used for trade decisions. The scanner's current swing entry trigger still references the latest 5-minute aggregate; it is not yet a fully separate swing execution model. Option hedging remains manually constructed and does not yet consume the confluence engine to select option legs or coordinate basket exits.
