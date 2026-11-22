# Design

BTCGate turns public market data into per-coin columns that any Freqtrade strategy can read: how big the next move is
likely to be, whether a coin is in a known-dangerous state (delisting, hack, unlock), and, rarely, a lean on direction.
Three rules shape everything below:

1. **Causal.** A column at candle t uses only data that existed when t closed. Every module has a test that its past
   values do not change when later data is added, and the live monitor is compared event by event with the research code.
2. **Same live and in a backtest.** The functions take candles and return columns; the monitor and a backtest call the
   same functions on the same data (the Binance twin below), so a backtest sees what the live bot would have seen.
3. **Honest labels.** Each column's evidence (and its failures) is written next to it; see `methodology.md`.

## Architecture

```
                  public APIs / archives (Binance, Bybit, OKX, Gate, Deribit, Hyperliquid, Coinalyze, DefiLlama, Upbit)
                                   |
        background jobs in the monitor (threads, never block a loop)
          liquidation recorders (4 exchanges, start at boot) . OI snapshots . Binance twin sync . DVOL . unlocks
          announcements (60 s) . Hyperliquid (hourly) . daily feeder (funding, Coinalyze flow) . efficacy (daily)
                                   |
                 SQLite stores in user_data/ (WAL, 30 s busy timeout)
          btcgate_monitor.sqlite (labels, ledger, raw recordings) . btcgate_binance.sqlite (Binance twin)
                                   |
        btcgate/ functions (candles in, columns out) <-- the same calls in backtests
                                   |
        BTCGateMonitor (a Freqtrade strategy) -> columns per pair and candle -> Telegram, ledger, test trades
        your own strategy -> imports the same functions (docs/strategy_guide.md)
```

The monitor is a Freqtrade strategy so that it runs where users already run bots, on their own pairlist. Its trades are
only test trades (the ledger); it never trades on its own labels.

## Modules (`user_data/strategies/btcgate/`)

| file | what it does |
|---|---|
| `regime.py` | daily and rolling 24 h turbulence, trend, risk regime per coin and BTC (row t uses rows <= t) |
| `fast.py` | fast volume (15 min spike vs 25 days), fast OI (1 h build-up), fast direction (catch-up, absorb), open interest change percentile |
| `risk.py` | big-move probability from 1 h / 24 h volatility, DVOL, fast volume and the US open (frozen weights) |
| `footprint.py` | contested spikes and forced moves from 5m taker volume |
| `flow.py` | liquidation / crowding / taker scores and the Coinalyze loader (experimental, weak in 2025-26) |
| `dvol.py` | Deribit BTC DVOL, hourly; the 6 h jump |
| `calendar.py` | FOMC, US open, big token unlocks |
| `unlocks.py` | unlock schedules from DefiLlama's emission files |
| `buyback.py` | holder revenue (buybacks, staking payouts) as % of market cap, for the scanner |
| `announcements.py` | locks: Binance delistings and monitoring tags, Upbit warnings, hacks on small chains |
| `liquidations.py` | live liquidation recorders (Bybit, Binance, OKX, Gate) |
| `oi.py` | open interest snapshots: live APIs, Binance archive for history |
| `binance.py` | the Binance twin: candles with taker volume, funding and OI from Binance's public data, used as the signal source whatever exchange the bot trades |
| `hyperliquid.py` | hourly Hyperliquid snapshots (our own OI / funding history) |
| `efficacy.py` | weekly status per component (WORKING / DECAYING / DEAD / REVIVING) on matured outcomes only |
| `combine.py` | the switchboard: modules that are on feed the combined outputs |
| `alerts.py` | Telegram: alerts for a watch list, coin readings on request |
| `settings.py` | one settings section per module; the json only overrides defaults |
| `db.py` | SQLite connections that are always closed, WAL + busy timeout |
| `validate.py`, `stateful.py`, `compat.py` | validation kit, optional statistical regime models, old names for old research scripts |

## Data

| store / table | holds | archived publicly elsewhere? | ~ per year (166 pairs) |
|---|---|---|---|
| binance `kline` | 5m / 15m / 1h / 1d candles with taker volume | yes (Binance) | 3.7 GB |
| binance `oi`, monitor `oi` | open interest snapshots | yes (Binance metrics) | 1.7 + 0.4 GB |
| binance `funding` | funding history | yes | < 0.1 GB |
| `liquidations`, `liquidations_binance` / `_okx` / `_gate` | every liquidation on 4 exchanges | **no**: only what is recorded live exists | ~1 GB |
| `hl_ctx` | Hyperliquid market context, hourly | **no** | 0.4 GB |
| `fast`, `fast_events`, `rolling`, `daily`, `taker`, `dvol` | computed layers and inputs | recomputable | ~1.2 GB |
| `announcements`, `unlocks`, `signals`, `efficacy` | events, schedules, the forward-test ledger | partly | small |

Liquidations and Hyperliquid context exist only as long as the monitor records them, so the recorders start as the bot
starts. A copy of a live database must include its `-wal` file (or use SQLite's backup).

## Checks

- Causality and warm-up tests per module in `tests/` (values up to a cut are identical without the later data).
- Parity: live inputs and events compared with the research code (Deribit DVOL, unlock schedules, hack / Upbit locks,
  flow columns, calendar hours).
- Freqtrade's `lookahead-analysis` and `recursive-analysis` on strategies that use the columns.
- Evidence and pass bars: `methodology.md`. Forward scoring: the ledger (`tools/ledger_report.py`).

## Limits

- No general direction signal: footprint and order flow direction failed every test; catch-up is the one small lean.
- Risk columns say how big, not which way; they help where a big move costs more than it pays (leverage), and can hurt
  strategies that earn their money in big moves.
- The monitor holds ~1.5-1.8 GB for ~166 pairs; it caps glibc malloc arenas and trims freed memory every loop.
- Data that is not archived elsewhere is lost while the monitor is down (a restart now costs a minute or two).

## Appendix: the original regime design (2026-09-27)

Rule based, causal labels on several axes plus a validation kit that checks every label against random labels with the
same run lengths. HMM filter, BOCPD and a jump model are there as optional research tools.

```
btcgate/regime.py      compute_regime(df, RegimeConfig) -> df + regime_* columns
btcgate/validate.py    causality / warm-up, forward stats, random baselines, flips + lag, gate backtest, trade labels
btcgate/stateful.py    hmm forward filter, bocpd variance breaks, jump model
examples/run_demo.py   btc + 5 alts daily (coin metrics closes) -> results/demo/*.csv
tests/test_causality.py
bench/benchmark.py
```

Needs numpy, pandas, scipy (numba optional). Optional: hmmlearn, jumpmodels, ruptures, statsmodels.

## Output columns

| column | type | meaning |
|---|---|---|
| `regime_trend` | int8 | -1 bear / 0 neutral / 1 bull |
| `regime_trend_z` | float | log(close / ema) scaled by bar vol, ~1 sd on a random walk, any coin / tf |
| `regime_chop` | int8 | 0 choppy / 1 mixed / 2 trending |
| `regime_er_norm` | float | efficiency ratio x sqrt(n), ~1 on a random walk |
| `regime_vol` | int8 | 0 low / 1 mid / 2 high (trailing terciles with +/-5 % bands) |
| `regime_vol_sigma`, `regime_vol_pct` | float | realised vol per bar, trailing rank |
| `regime_dd`, `regime_dd_units` | float | drawdown from rolling max, and in vol units |
| `regime_risk` | int8 | 0 calm up / 1 volatile up / 2 range / 3 slow bleed / 4 stress |
| `regime_crowd` (+ `_pct`) | int8 | -1/0/1 from trailing funding rank, only with a funding column |

-9 = warm-up. `required_history(cfg)` gives the min bars (600 by default, 3x the ema span), use it for
`startup_candle_count`.

## Checks

- causal: recompute on df[:t+1] at random t, all columns, 200/200 identical on btc daily
- live = backtest: last row from 800 candles matches full history at 40 random dates (scores < 0.001 apart)
- smoothing is causal only (confirm, hysteresis, lock-out). dropping short segments isn't causal so it's not in here
- hmmlearn predict_proba looks ahead (moved up to 0.60 when the future was cut), use the forward filter instead

## Timeframes (800 live candles)

| axis | compute on | why |
|---|---|---|
| market trend / vol / risk | btc 1d | 800 days fits ema200 + a 1 year vol rank |
| own chop, short vol | pair 1h | 800h = 33 days, 5m / 15m is too short and time of day seasonal |
| execution | 5m / 15m | merge the above with merge_informative_pair (closed candles only) |

`scale_bars(days, timeframe)` scales windows, thresholds are unit free.

## How to validate a label

1. check_causality, check_warmup (+ freqtrade lookahead-analysis, recursive-analysis)
2. forward stats per state at 1 / 3 / 7 / 30 bars
3. separation vs 300-500 random label series, per era (2017-18, 2019, 2020-21, 2022, 2023-24, 2025-26)
4. flip rate and turning point lag, pick confirm / bands off the frontier
5. money: gate vs random gates, then your own trades through label_trades with and without the gate

## Demo results (btc daily 2013-2026, close only, results/demo/)

- ema200 gates: sharpe 1.00-1.13 vs 0.84 buy and hold, smaller drawdowns, beat 91-100 % of random gates. but the 30
  day return gap bull vs bear is only just better than random (p ~0.04) and flips sign by era. it avoids drawdowns, it
  doesn't forecast
- 2 bar confirm on close vs ema200: flips 7.8 -> 4.9 a year, short runs 48 % -> 24 %, +1 day lag. cheapest fix
- vol terciles separate future vol well (p 0.005) and persist, but don't separate -10 % drops
- chop doesn't predict future trend quality, weak help for a 20 day momentum rule
- alts (eth, xrp, ltc, ada, doge): btc's regime beat each alt's own for 4 of 5, btc flipped first 57-77 % of the time

## Compute (1 core, 800 candles, bench/benchmark.py)

rules ~5 ms a pair (0.8s for 150 pairs), hmm filter 0.3 ms, hmm refit 13 ms, bocpd 9 ms, jump model 3 ms (refit
150 ms), hurst 10 ms. fits a 5 minute loop for 150 pairs, refits belong in a scheduled job.

## Limits

close only demo data, alt list is survivor biased, forward windows overlap (use the random label p values, not
t-stats), hmm and jump models need walk forward refits.
