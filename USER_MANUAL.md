# Confluence Paper Trader — User Manual

**Application:** Confluence Paper Trader  
**Repository:** `vinothcode/confluence-paper-trader`  
**Mode:** Paper trading and market-research only

This manual explains how to install, configure and use the current application. The app stores simulated trades locally and uses Upstox market-data and margin-calculation APIs where configured. **It does not place, modify or cancel real broker orders.**

---

## 1. What the application does

The workspace combines:

- A virtual portfolio and trade ledger.
- Manual paper trades for Intraday, Swing and multi-leg Option Hedging.
- A watchlist of NSE stocks and indices, with sector/index classification.
- A historical 30-minute strategy backtest for individual instruments, the watchlist or selected sectors.
- A machine-learning research area with classification and high/low regression models.
- A sector trend screen to shortlist stocks before batch ML training.
- An NSE F&O futures scanner with multi-timeframe technical context and rule-based confluence.
- A manual signal intake page for risk-sized paper execution.
- Upstox margin estimation for eligible paper entries.

The app is a research and practice environment. Simulated fills, P&L, margin and backtest results are not equivalent to actual exchange execution.

## 2. Main navigation

Use the left sidebar to open these pages:

| Page | Purpose |
|---|---|
| Overview | Virtual equity, available-funds estimate, open positions and P&L summary |
| Paper Trade | Enter a manual trade or ask the scanner to fill a suggested setup into the form |
| Historical Backtest | Replay historical 30-minute data and view trade results/equity curve |
| Open Positions | Review open simulated positions and update/close them |
| Trade History | Review completed and previous paper trades |
| Watchlist | Import, filter and maintain NSE stocks/indices |
| ML Learning Lab | Train/retrain models, compare model results and screen sectors |
| Analysis Lab | Scan the current NSE F&O futures universe |
| Auto Paper Trading | Validate a manually supplied signal and create a risk-sized paper position |
| Settings | Configure virtual capital and strategy/margin settings |

The app shows a **PAPER MODE** notice in the sidebar. This is intentional.

## 3. First-time setup

### 3.1 Requirements

- Windows, macOS or Linux computer.
- Python 3.10 or later is recommended.
- Internet connection.
- Upstox API access token for market-data and margin features.
- Git, if you are cloning the repository.

### 3.2 Download the project

Clone the repository or download it as a ZIP from:

https://github.com/vinothcode/confluence-paper-trader

Open a terminal in the project folder.

### 3.3 Create a Python environment

**Windows PowerShell / Command Prompt**

```powershell
python -m venv .venv
.venv\\Scripts\\activate
pip install -r requirements.txt
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3.4 Configure the Upstox access token

For a local run, create a file named `.env` in the project folder:

```ini
UPSTOX_ACCESS_TOKEN=your_upstox_access_token
```

For Streamlit Community Cloud, open the app's **Settings → Secrets** area and add:

```toml
UPSTOX_ACCESS_TOKEN = "your_upstox_access_token"
```

Keep the token private. Do not paste it into source code, commit it to GitHub, or share screenshots that reveal it. Access tokens may expire; replace an expired token with a valid one.

Some pages can display locally saved information without a token, but market-data scanning, historical downloads, ML training and Upstox margin checks require a valid token.

### 3.5 Start the app

```bash
streamlit run app.py
```

Streamlit prints a local address, usually `http://localhost:8501`. Open it in your browser.

## 4. Understanding the portfolio overview

The Overview page provides four headline figures:

- **Virtual equity:** starting virtual capital plus realised and unrealised simulated P&L.
- **Available funds:** approximate equity less the mark-value exposure of open positions.
- **Unrealised P&L:** simulated P&L on open positions using their latest saved mark prices.
- **Realised P&L:** simulated P&L on closed positions.

The page also shows open paper positions, a realised/unrealised P&L chart and recent activity.

**Important:** Available funds are an approximate cash calculation. Futures/options contract multipliers and exchange margin are not fully represented in this headline figure. Use the margin check shown during eligible trade entry as a separate estimate.

## 5. Watchlist management

Open **Watchlist** to maintain the stock/index universe used by other parts of the app.

Typical workflow:

1. Load or refresh the NSE universe.
2. Filter the list by sector or index.
3. Select the stocks you want to keep.
4. Import the selected stocks into the watchlist.
5. Add or remove individual symbols when needed.
6. Download the watchlist CSV for external review.

Sector classification is based on the NIFTY 500 classification source used by the app. Some symbols may appear as **Unclassified** if no sector mapping is available. Index membership and sector classification are not guaranteed to update instantly with exchange changes.

The Historical Backtest page also provides a sector-wise import path. Stocks imported there are saved to the same Watchlist table.

## 6. Creating a paper trade

Open **Paper Trade**.

### 6.1 Choose the trade type

Select one of:

- **Intraday**
- **Swing**
- **Option Hedging**

### 6.2 Use automatic setup selection (optional)

1. Select Intraday or Swing.
2. Click **Find best setup automatically**.
3. Wait for the scan to complete.
4. Review the symbol, direction, quantity, entry, stop-loss, target and confluence notes filled into the form.
5. Check that the levels and quantity are suitable for your test.
6. Submit the form to create the simulated position.

The automatic selector scans NSE F&O underlyings and ranks eligible candidates using the scanner's score and structure context. It excludes symbols that already have an open position and applies its current eligibility rules. **The button fills the form; it does not itself submit the trade.**

For **Option Hedging**, the selector can identify an underlying only. You must manually choose and enter the option legs. The app does not automatically choose option strikes from a live option chain in this release.

### 6.3 Enter a manual trade

If you do not use automatic selection, enter the instrument and trade details in the form. Check:

- Correct symbol and instrument type.
- Long or short direction.
- Quantity.
- Entry price.
- Stop-loss and target.
- Expiry and strike details when applicable.
- Notes describing why the trade is being tested.

Review the margin response if the form requests an Upstox margin estimate. A margin failure or missing token may prevent the paper entry. The margin API call is a calculation only; it is not an order request.

### 6.4 Option Hedging

The app supports linked multi-leg paper strategies, including:

- Bull Call Spread
- Bear Put Spread
- Bear Call Spread
- Bull Put Spread
- Long Straddle
- Long Strangle
- Iron Condor
- Protective Put
- Custom multi-leg

Enter each leg with its option type (CE/PE), strike, expiry, BUY/SELL side, quantity/lot size and premium. The app stores the legs under a linked hedge group and can request a basket margin estimate.

At present, each leg is marked and closed separately. A complete combined payoff graph, live Greeks-based selection, coordinated basket exit and fully modelled strategy-level P&L are not implemented.

## 7. Open Positions and Trade History

### Open Positions

Use this page to:

1. Review each open simulated position.
2. Enter/update its reference mark price when the page provides that control.
3. Check the displayed unrealised P&L.
4. Close the paper position when you want to record an exit.

The current app does not run a permanent live quote monitor for every open position. Stop-loss and target checks are triggered only in the workflows that explicitly perform a mark-price check; do not assume that every open position is being watched continuously in the background.

For option hedges, manage each leg according to the controls shown for that leg.

### Trade History

Use Trade History to inspect completed and previous paper trades, including recorded entry/exit details and P&L. Use the available CSV export to analyse the ledger in Excel.

## 8. Historical Backtest

Open **Historical Backtest** to test the baseline strategy against historical 30-minute candles.

### 8.1 Choose the universe

Select one of:

- **One stock / index:** test a single NSE equity or index instrument.
- **All stocks in Watchlist:** test the symbols saved in your Watchlist that can be matched to the current Upstox instrument master.
- **Import / backtest by sector:** load the NSE sector-wise universe, select one or more sectors, and backtest those stocks directly. You can also import the selected sector stocks into Watchlist.

If the watchlist universe shows zero matches, use **Import / backtest by sector**, load the NSE universe and import the desired sector stocks. Check the mapping diagnostics if some symbols are skipped.

### 8.2 Set the test parameters

- **Historical period:** 30, 45 or 60 calendar days.
- **Reward / risk:** choose the target multiple offered in the page.
- **Starting equity:** initial value for the research equity curve.
- **Modules:** Intraday, Swing and/or Option Hedging.
- **Capital allocated per simulated trade:** fixed cash allocation used to translate each Intraday/Swing trade's percentage return into cash P&L.

Click **Run historical replay** and wait for the progress bar to finish. Large sector/watchlist runs can take time because each symbol requires historical data.

### 8.3 Read the results

The page can show:

- Stock/module summary, trade count, win rate, net points, profit factor and drawdown.
- Historical trade rows with entry/exit and exit reason.
- Portfolio equity curve.
- CSV downloads for summary, trades and option-underlying candidates.

Completed Intraday/Swing outcomes are saved in the historical ML research journal and can later be viewed in ML Learning Lab.

**Backtest limitations**

- The baseline uses EMA20/EMA50 alignment and a breakout of the prior 20-bar high/low.
- Entry is simulated at the next 30-minute candle open.
- Stop-loss is checked before target if both are touched in the same candle.
- Transaction costs, slippage, market impact and futures rollover are not included.
- Candles do not provide tick-level execution detail.
- The equity curve applies a fixed allocation to each completed trade and does not reserve capital for overlapping positions.
- **Option Hedging is not a historical options backtest.** It reports underlying directional candidates only; option premiums, historical Greeks and multi-leg payoff are not simulated.

Treat results as comparative research, not a prediction of future returns.

## 9. ML Learning Lab

Open **ML Learning Lab** to train and compare models on Upstox historical candles.

### 9.1 Single-instrument learning

Choose a supported stock/index, timeframe and forecast horizon, then use the training control to fit the models.

The current model families include:

**Direction classification (14 model families):** Logistic Regression, KNN, RBF SVM, Decision Tree, Random Forest, Extra Trees, Gradient Boosting, Histogram Gradient Boosting, AdaBoost, Gaussian Naive Bayes, Linear Discriminant Analysis, Quadratic Discriminant Analysis, MLP and SGD Modified Huber.

**High/low regression (6 model families):** Random Forest, Extra Trees, Gradient Boosting, Histogram Gradient Boosting, Ridge and KNN.

The app reports a median-probability direction ensemble, model comparison metrics and forecast high/low estimates. Classification metrics include measures such as balanced accuracy, precision, recall, F1, MCC, Brier score and ROC-AUC where calculable. Regression reporting includes MAE/RMSE and error-derived stop buffers.

### 9.2 Repeated retraining

When **Automatically retrain when a new bar arrives** is enabled, the page checks for a new candle on its five-minute refresh cycle while the ML page remains open. A new bar triggers a fresh batch fit on the expanded history.

This is **repeated batch retraining**, not online/streaming learning. The page must remain open for the browser refresh cycle to operate. If the auto-refresh dependency is unavailable, the app may require a manual rerun/retrain.

### 9.3 Batch training

The batch section allows you to train selected groups of instruments. Available universe modes include single instrument, all NSE stocks, NSE F&O stocks, selected NIFTY constituent groups and **Sector trend filtered stocks**. Choose the timeframe and forecast horizon, then set the maximum instrument cap.

For a large batch, start with a small cap (for example 25) to check data availability and runtime. Larger runs may be slow or hit API limits. Review the success/failure count and open the training diagnostics to see instruments that were skipped.

Batch training records model summaries in the local database and provides a CSV export. It does not create paper trades.

### 9.4 Sector trend analyzer

To screen a sector before ML training:

1. In the batch universe selector, choose **Sector trend filtered stocks**.
2. Select the sector.
3. Choose **All**, **Bullish** or **Bearish** trend.
4. Set the minimum trend breadth percentage.
5. Click **Analyze sector trend**.
6. Review the sector breadth statistics and stock-wise table.
7. Download the trend report if required.
8. Select the trend filter you want and continue to **Train / retrain selected universe**.

The trend screen uses daily candles, EMA20, EMA50 and the 20-session return. A stock is labelled **BULLISH** when close > EMA20 > EMA50, **BEARISH** when close < EMA20 < EMA50, and **SIDEWAYS** otherwise. The breadth threshold is a filter on the sector's bullish or bearish share; it is not a model-confidence score.

If the selected direction does not meet the minimum breadth threshold, the app will not pass that direction's stocks into the ML batch. Review the displayed breadth before training.

### 9.5 Historical outcomes for ML

The bottom of the ML page displays recent completed backtest outcomes saved in the historical journal and provides a CSV download. Run Historical Backtest first to populate this journal.

**ML limitations:** Results are estimates from historical data. Chronological holdout and a forecast-horizon gap are used, but this does not remove regime risk, data quality issues or overfitting. Retraining does not guarantee improved accuracy or profitability. Evaluate future unseen performance and include realistic costs/slippage in any later assessment.

## 10. Analysis Lab — NSE F&O scanner

Open **Analysis Lab** to scan the current NSE F&O futures universe.

### 10.1 Configure the scan

- Set **Risk per trade (%)**.
- Set **Maximum scanner positions**.
- Set **Minimum confluence score**.
- Decide whether **Automatically create qualifying paper trades** should be enabled.
- Click **Run full scan now** when you want to start a scan manually.

The page can refresh every five minutes while it remains open in the browser, if the auto-refresh package is installed. Closing the page stops this session-based refresh.

### 10.2 Review candidate tabs

- **Intraday candidates:** current multi-timeframe direction, breakout and confluence context.
- **Swing candidates:** candidates where daily and 30-minute trend agree, with the same caution that the entry trigger still uses the latest 5-minute aggregate.
- **Options:** explains why automatic option selection is disabled in this release.
- **Rejected / diagnostics:** symbols for which required candles, ATR or other data could not be obtained.

Displayed context includes daily/4h/1h/15m/5m direction, entry/stop/target references, scanner score, structure score, BOS, liquidity sweep, Elliott context, harmonic matches and nearby demand/supply zones where available.

### 10.3 Automatic paper execution

If the automatic paper-trade toggle is on, qualifying candidates may be opened as simulated futures positions after risk sizing, lot-size rounding, duplicate-open-position checks and Upstox margin validation.

The sizing calculation uses virtual equity, the risk percentage and the entry-to-stop distance, then rounds down to a valid lot multiple. The maximum scanner position count limits the number of new positions in that scan.

Review the rejected list and the Open Positions page after the scan. This feature creates **paper positions only**.

### 10.4 Understand the analysis labels

The confluence engine is rule-based and approximate:

- **Supply/demand:** pivot-candle zones with fresh/retested status.
- **BOS:** simplified swing-break detection.
- **Liquidity sweep:** wick through a prior pivot followed by a close back across it.
- **Harmonics:** approximate pivot-ratio checks for Gartley, Bat, Butterfly and Crab.
- **Elliott context:** swing-sequence heuristic for higher-high/higher-low or lower-high/lower-low structure; it is not a formal Elliott Wave count.

These labels are supporting context, not proof of institutional order flow or a guaranteed reversal.

## 11. Auto Paper Trading

Use this page when you already have a signal from your own analysis and want the app to validate and size a simulated position.

1. Set risk per trade, maximum position value and minimum confluence score.
2. Enter the symbol and choose Bullish or Bearish.
3. Enter confluence score, entry, stop-loss and target.
4. Enter the contract/lot multiplier if the instrument requires it.
5. Click **Validate and open paper position**.

For a bullish signal, the required order is **stop-loss < entry < target**. For a bearish signal, it is **target < entry < stop-loss**. The app rejects invalid levels, scores below the threshold and duplicate open positions.

Quantity is constrained by the risk budget and maximum position-value percentage. This page accepts a manually entered signal; it is not a continuously running strategy engine. Stop/target checks occur when a reference mark price is submitted in the relevant workflow, not through an always-on quote service.

## 12. Settings and risk controls

Open **Settings** to review the virtual starting capital and the strategy-specific virtual margin allocations and per-trade limits exposed by the app.

Use conservative values while learning. If the app rejects a trade because of the margin allocation or per-trade cap, review the configured virtual allocation and existing open reservations rather than assuming the broker will accept the trade.

Changing virtual capital changes the paper portfolio calculations; it does not add money to an Upstox account.

## 13. Data storage, exports and backups

The app uses local SQLite databases under the project `data/` folder:

- `paper_trader.db`: settings, watchlist, paper positions, margin reservations, ML run summaries and historical backtest journal.
- `market_history.sqlite`: cached historical OHLCV candles used by the confluence/history modules.

Download CSV exports from the relevant pages for offline analysis. Back up the complete `data/` folder periodically when running locally. Do not delete the database files unless you intend to reset the corresponding local history.

On hosted environments, local disk may be ephemeral. A restart, redeploy or instance replacement can remove locally stored SQLite data. Use persistent storage or a managed database before relying on long-term records.

## 14. Troubleshooting

| Problem | What to check |
|---|---|
| Missing/expired access token | Update `UPSTOX_ACCESS_TOKEN` in `.env` or Streamlit Secrets, then restart/rerun the app |
| Instrument master cannot load | Check internet access and retry; Upstox's instrument master is downloaded from its public assets endpoint |
| No candles / insufficient history | Check the token, instrument availability, selected timeframe and whether Upstox returns enough candles |
| Margin calculation fails | Confirm a valid token, exact instrument key, valid lot-multiple quantity and supported product |
| Watchlist symbols do not match | Refresh/import the NSE sector-wise universe and inspect the mapping diagnostics |
| Backtest takes a long time | Reduce the number of sectors/stocks, test one module first, or use a smaller watchlist |
| Some ML instruments fail | Open the training error expander; common causes include insufficient candles, missing instrument keys or API errors |
| Scanner does not refresh | Keep Analysis Lab open; check that `streamlit-autorefresh` is installed and the app has restarted after dependency installation |
| Local history appears missing on hosted app | Check whether the hosting platform has reset its ephemeral storage; restore a backup or use persistent storage |

## 15. Safe-use checklist

Before treating any output as useful research:

- Confirm the symbol, instrument and expiry.
- Check whether the displayed candle is current and whether the market is open.
- Inspect the chart and validate the entry/stop/target manually.
- Check quantity, lot size and margin assumptions.
- Compare the signal with independent analysis.
- Backtest across more than one market regime.
- Include brokerage, taxes, spread, slippage and liquidity assumptions in your own evaluation.
- Do not infer future performance from one backtest or one ML score.
- Keep the app in paper mode; no live order-placement function is provided.

---

## 16. Important limitations at a glance

| Area | Current limitation |
|---|---|
| Execution | Paper trading only; no real broker orders |
| Live monitoring | No persistent background worker or always-on quote-based exit monitor |
| Scanner refresh | Five-minute refresh is browser-session dependent |
| Swing logic | Current scanner trigger still references a 5-minute aggregate; not a fully separate swing execution model |
| Options | No live option-chain/Greeks-based auto-selection; no full combined hedge payoff/exit engine |
| Historical options | Option Hedging backtest is only an underlying directional-candidate report |
| Confluence | SMC, zones, harmonic patterns and Elliott context are simplified heuristics |
| ML | Repeated batch fitting, not online learning; no guaranteed accuracy or profit |
| Backtest | No realistic fees/slippage/market impact; 30-minute candle simulation has execution limitations |
| Persistence | SQLite on hosted ephemeral storage may be lost after restart/redeploy |

For code changes, bug reports and version history, use the project repository:
https://github.com/vinothcode/confluence-paper-trader
