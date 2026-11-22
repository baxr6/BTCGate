# BTCGate

BTCGate labels market conditions for every coin and for BTC, for use with [Freqtrade](https://www.freqtrade.io).
It covers turbulence, trend, direction and a set of fast warning layers. Everything is calculated from closed candles
only, so a backtest sees exactly what the live bot sees. BTCGate does not trade. The labels are meant for sizing down or
protecting trades when conditions get dangerous, not as entry signals.

The aim is information you can trust and use your own way. Each column is tested against random days on data it was not
built on, and the result is written next to it, including the tests that found nothing (no general direction, no
footprint direction). There is no single recipe that makes every strategy better: whether a risk label helps depends on
the strategy, so test it on yours. Most of the information is about how big the next move is likely to be, which matters
most where a big move hurts more than it helps, such as leverage.

New here? [docs/HELP.md](docs/HELP.md) covers install, Telegram, every command and troubleshooting.

## At a glance

✅ confirmed on data it was not built on · 🧪 experimental, being forward tested · ⚠️ weaker evidence · ❌ tested, no edge

**Risk and size** (how big the next move is likely to be, not which way)

| Module | What it does | Effect | Status |
|---|---|---|---|
| Daily turbulence | normal / elevated / HIGH per coin from volume and funding | HIGH days: about 1.5x as many 15 %+ moves | ✅ \* |
| Rolling 24 h turbulence | the same, recalculated every hour | reacts hours before the daily label | ✅ \* |
| Trend and regime | bull / neutral / bear and a risk regime per coin and BTC | a description, not a forecast | ✅ as a label |
| Fast volume | 15 minute volume spike (z >= 3) | big 4 h moves 2.7-5.7x as likely, 10-13 h before the 24 h flag | ✅ \*\* |
| Fast OI | 1 hour open interest build-up | 2.2-2.5x on top of both volume flags | ✅ \*\* |
| DVOL jump | BTC options volatility up >= 5 % in 6 h | 2.2-3.8x on top of turbulence | ✅ \*\* |
| FOMC | 24 h after a Fed statement | moves 1.3-2.4x normal size | ✅ \* |
| US open | weekdays 13:00-16:00 UTC | big 4 h moves 1.2-1.6x as likely | ✅ \*\* |
| Token unlocks | 7 days before to 1 day after an unlock >= 5 % of supply | -5.2 % vs -1.5 % against BTC | ⚠️ \*\*\* |
| Contested spike | volume spike with heavy buying and selling | big move rate x1.2-1.3 | ✅ \*\*\* |
| Risk probability | chance of a 4 h move >= 3x the coin's usual one, from 24 h / 1 h volatility, DVOL, fast volume and the US open | beats volatility alone: AUC 0.716 vs 0.705 (majors 2024-26), 0.704 vs 0.695 (unseen alts) | ✅ \*\* |
| Open interest change | how unusual the last 5 min of OI change is (both tails) | big moves ~2x raw / 1.2-1.4x matched at the 1 % tails; adds nothing to the risk probability | ⚠️ information only |
| Book concentration | how many independent bets a bot's open trades are, and the likely 24 h swing of the book | counting trades as independent understates the swing up to 6.7x; the 30 day covariance forecast is calibrated (0.8-1.0), 12 long alts = 1.7-2.0 bets | ✅ \*\*\*\* |

**Locks** (stay out of a coin)

| Module | What it does | Effect | Status |
|---|---|---|---|
| Binance delisting | locks the coin at the announcement | -13 to -18 % in the first hour, -5 to -8.5 % the next day | ✅ \*\* |
| Binance monitoring tag | locks while tagged | -2 to -7 % the next day, 76 % later delisted | ✅ \*\* |
| Upbit warning | locks while warned | -2 to -5 % the next day | ⚠️ small sample |
| Hack on a small chain | locks the chain's token for 7 days | -11 % vs -1.6 % over 7 days | ✅ \*\*\* |
| Hack on a protocol with its own token | locks that token for 7 days, on any chain | -7.7 % vs -1.9 % over 7 days | ✅ \*\*\* |

**Direction** (which way)

| Module | What it does | Effect | Status |
|---|---|---|---|
| Catch-up | BTC is rising and a coin has lagged it over the last 30 days while holding the top half of its range; when that coin gets its first volume spike in 24 h, expect it to move up | goes up 58-60 % of the time vs 50 % for the same coins without a spike; +0.6 pts (2021-23) / +2.2 pts (2024-25) more per trade | 🧪 \*\* |
| Catch-up base | a catch-up where the coin also had a volume spike at its 30-day low in the previous week (buyers already stepped in at the bottom) | about 71 % went up (72 calls) | 🧪 small sample |
| Absorb warning | spike that fails to lift price in a BTC downtrend | no better than random: it fires on days the whole market falls, not on the weaker coin; blocking longs on it cost profit, shorting on it lost to random shorts at every stop and hold tested (forward ledger + 2021-26) | ❌ label kept, information only |
| Forced move | big aggressive move while open interest drains | reverts +8.8 bp more within the hour | ✅ \*\* (a warning; the fade alone is near costs) |
| Delisting short (paper) | short 30 min after a coin delisting, +15 % stop, 24 h | +6.4 % (all 64 perp delistings 2023-26) / +5.4 % (2026) | 🧪 forward test |
| OKX delisting short (paper) | short 30 min after an OKX spot coin delisting, +15 % stop, 24 h | +4.2 %, 79 % win (19 events 2024-26, one short of the pre-set 20) | 🧪 forward test |
| Footprint / order flow direction | order flow delta at spikes and entries; per-price-level footprint from every Binance trade | none beyond the candle (4 tests), and no direction in a 45-look pre-registered study (15 majors + 15 unseen alts, 2021-26): zones, unfinished extremes, absorption and short-term flow all failed | ❌ |

\* Binance and Bybit, 2021-26, replicated across both exchanges.

\*\* pre-registered: fit 2021-23, holdout 2024-25, 2026 held out until the rule was fixed; null = shuffled labels within coin and month.

\*\*\* confirmed on coins not used to build the rule (141 coins for contested spikes, 94 for hacks); the unlock cut-off was chosen after the holdout, so weaker.

\*\*\*\* random books of 2-12 coins drawn daily from the 100 most liquid Binance perps, 2021-23 and 2024-25 separately, forecast vs the independent-trades baseline (QLIKE, Newey-West t 2.4-11.8 in every case).

What it does not do: predict direction in general (catch-up is the one lean that holds up, and it is small); improve a
strategy by switching markets off (gating halved the trades without making the rest better); spot markets, or coins
with no perpetual market. Everything is measured on Binance data and runs on any Freqtrade futures exchange; a live
signal ledger scores each module forward (first reviewed 6 November 2026, next review 28 December 2026).

## How it is tested

Rules are written down before a test runs, built on 15 large coins 2021-2023, then checked once, unchanged, on 2024-2026
and on coins never used to build them; a result counts only if it holds in every check. Statistics are per market day,
against shuffled or random-day controls, and risk columns must beat plain recent volatility. Details, statistics and
pass bars: [docs/methodology.md](docs/methodology.md).

## Components

| component | output | status |
|---|---|---|
| turbulence | `btcgate_turb`: 0 normal, 1 ELEVATED, 2 HIGH, from volume spikes and funding extremes | validated, about 1.5 times more big moves on HIGH days (size, not direction) |
| rolling turbulence | `btcgate_r_turb`: the same on a rolling 24 hour window, updated every closed hour | validated, 1.48 times lift, about 12 hours earlier |
| trend | `btcgate_trend`: -1 bear, 0 neutral, 1 bull (daily) | label only |
| risk regime | `btcgate_risk`: calm uptrend, volatile uptrend, range, slow bleed, stress | label only |
| direction | `btcgate_direction_score` from liquidations, long/short crowding and taker flow | experimental: weak but present in 2024-26 (trades against it about 0.06 R a day worse, 81 coins), absent in 2021-23; on forward test as ledger rule R5 |
| efficacy | weekly status per component: WORKING, DECAYING, DEAD or REVIVING | monitoring |
| FOMC | `btcgate_fomc` is 1 for 24 hours after a scheduled Fed statement, `btcgate_fomc_hours` counts down to the next one | validated for size (1.3-2.4 times bigger 24 hour moves), no direction |
| contested spike | `btcgate_fp_contested` (1 on the first fast volume switch-on in 24 hours with balanced flow) and `btcgate_fp_d15` (raw 15 minute taker imbalance, -1..+1, every candle) | confirmed on unseen coins: bigger 4 hour moves, size not direction |
| forced move | `btcgate_forced` (-1 forced dump, +1 forced squeeze, 0), `btcgate_forced_z`, `btcgate_forced_poi` (raw inputs) | passed its pre-registered test (+8.8 bp more 60 minute reversal, CI +1.8..+16.6), same sign in every period; a warning, the fade alone is close to trading costs |
| DVOL jump | `btcgate_dvol_6h` (change of BTC DVOL over the last 6 closed hours) and `btcgate_dvol_jump` (1 when it is up 5 % or more) | confirmed in all three periods including 2026 (2.29 / 2.22 / 3.82 times as many big 4 hour moves beyond turbulence), no direction |
| US open | `btcgate_us_open` is 1 on weekdays 13:00-16:00 UTC | validated for size (1.2-1.6 times as many big 4 hour moves), no direction |
| token unlocks | `btcgate_unlock` is 1 from 7 days before a big cliff unlock (5 % or more of the unlocked supply) to the day after, `btcgate_unlock_days` counts down to the next one | confirmed on 2026 and unseen coins for 5 % or more (the cut-off was picked after the holdout, so weaker evidence). Schedules can be revised, the latest copy is used |
| fast volume | `btcgate_f_vol` (0/1) and `btcgate_f_vol_z`: last 15 minutes of volume against 25 days of 15 minute candles, on every 5 minute candle | validated, 2.7-5.7 times more big 4 hour moves beyond the 24 hour flag, 10.5-13 hours earlier |
| fast OI | `btcgate_f_oi` (0/1, build-up) and `btcgate_f_oi_z` (signed: positive while leverage builds, negative while it flushes): one hour change in open interest against 30 days of hourly changes, on every 5 minute candle | build-up validated, 2.1-2.4 times more big 4 hour moves beyond both volume flags. The flush side is kept as a value only, since it was not confirmed on 2026 data |
| fast direction | `btcgate_f_dir` (+1 lean up, -1 lean down, 0 none) and `btcgate_f_dir_why` (which rule fired: `catchup`, or `catchup_base` when a spike at the 30 day low came in the week before), set on the candle where fast volume switches on | up side experimental (catch-up into a coin lagging BTC during a BTC uptrend, about 58-60 % right recently). No down rule yet |
| absorb warning | `btcgate_f_warn` (1 = warning) and `btcgate_f_warn_why` (`absorb`), from the same call as fast direction | failed its review (no better than random), kept as information only |
| announcement locks | `btcgate_lock` (0/1) and `btcgate_lock_kind`: 1 Upbit warning, 2 Binance monitoring tag, 3 Binance delisting, 4 hack (small chain's token, or the hacked protocol's own token) | validated. Binance delistings and tags confirmed on 2026 data, Upbit warnings on a small sample, hack locks on unseen coins (DeFiLlama dates are daily, so the lock starts the next UTC day) |
| risk probability | `btcgate_risk_prob`: chance of a 4 h move >= 3x the coin's usual one (base rate ~11 %), from 1 h / 24 h volatility, DVOL, fast volume and the US open | validated for size, beats volatility alone; not a direction |
| open interest change | `btcgate_oi_pct` (0 = biggest 5 min OI drop of the last 30 days, 1 = biggest rise) and `btcgate_oi_ext` (0..1, either tail) | information only |

Every module can be switched on or off. The evidence and history are in [CHANGELOG.md](CHANGELOG.md) and the design
notes in [docs/design.md](docs/design.md).

## How fast a move gets picked up

This table checks how early each signal fired on 14 well known moves. Start and end are the low and high of each move,
picked in hindsight, and each entry shows how many hours into the move the signal fired and how much of the move had
already happened.

There are four signals:

- Impulse: a 6 hour move of at least 2.5 times the coin's own hourly volatility, with normal or higher volume. It is an
  early price signal and gives the direction. It counts when it fires in the direction of the move.
- Breakout: a close beyond the 20 day high or low. It is a later confirmation and also gives the direction.
- Fast volume and fast OI: the two warning layers described above. They say a big move is starting but not which way.
  They count at the first time they switch on inside the move. Where a layer was already on from earlier turbulence,
  that is marked with an asterisk and the later switch-on is shown.

| year | move | size | start | lasted | impulse | breakout | fast volume | fast OI |
|---|---|---|---|---|---|---|---|---|
| 2021 | SOL bull run | +881 % | 2021-07-20 09:00 | 50.7 days | +22 h, 2 % | +257 h, 6 % | +136 h, 4 % | no OI history |
| 2021 | ETH May crash | -68 % | 2021-05-12 14:00 | 7.0 days | +9 h, 18 % | +166 h, 69 % | +10 h, 24 % | no OI history |
| 2022 | BTC LUNA | -56 % | 2022-05-04 19:00 | 45 days | +19 h, 8 % | +20 h, 14 % | +20 h, 14 % * | +20 h, 8 % |
| 2022 | SOL FTX collapse | -76 % | 2022-11-05 16:00 | 4.2 days | +30 h, 19 % | +59 h, 42 % | +24 h, 13 % * | +2 h, 7 % * |
| 2023 | BTC SVB rebound | +59 % | 2023-03-10 10:00 | 34.8 days | +56 h, 13 % | +98 h, 55 % | +4 h, 6 % | +62 h, 21 % |
| 2023 | SOL Q4 run | +510 % | 2023-10-12 16:00 | 74.1 days | +168 h, 4 % | +180 h, 5 % | +0 h, 0 % | +93 h, 2 % |
| 2024 | XRP November run | +493 % | 2024-11-03 15:00 | 29.9 days | +59 h, 2 % | +158 h, 4 % | +0 h, 0 % | +27 h, 1 % |
| 2024 | ETH August carry unwind | -38 % | 2024-07-29 09:00 | 6.7 days | +101 h, 28 % | same hour | +102 h, 27 % | +8 h, 9 % * |
| 2025 | BTC April recovery | +50 % | 2025-04-07 07:00 | 45.4 days | +5 h, 8 % | +365 h, 39 % | +7 h, 9 % * | +16 h, 14 % |
| 2025 | ETH April recovery | +102 % | 2025-04-09 01:00 | 50 days | +16 h, 18 % (then -7.4 % the next day) | +698 h, 37 % | +0 h, 2 % | +0 h, 2 % |
| 2025 | SOL 10 October crash | -41 % | 2025-10-06 17:00 | 4.2 days | +25 h, 17 % | +100 h, 49 % | +21 h, 10 % | +14 h, 7 % |
| 2026 | BTC February crash | -39 % | 2026-01-14 20:00 | 22.2 days | +102 h, 14 % | +164 h, 27 % | +20 h, 3 % * | +20 h, 3 % * |
| 2026 | XRP August rally | +73 % | 2026-08-14 22:00 | 7.3 days | +112 h, 7 % | +118 h, 16 % | +0 h, 1 % | +77 h, 1 % * |
| 2026 | KAS September run | +43 % | 2026-09-16 08:00 | 5.5 days | missed (steady climb) | +78 h, 60 % | on before, no new switch-on * | +26 h, 20 % * |

The impulse caught 13 of the 14 moves, a median of 30 hours in with 13 % of the move done. It misses slow climbs like
KAS and has false starts like ETH in April 2025. The breakout comes later, a median of 138 hours in with 33 % done, but
it follows through.

One of the two fast layers switched on before the impulse on 10 of the 14 moves, often by days, at about the same time
on 3, and later on 1 (the 2021 SOL run). Fast OI was the only signal to catch the KAS run. The two fast layers cover
each other: where fast volume was late (FTX, the ETH August unwind, the SOL October crash), fast OI was early.

The fast layers only say that something big is starting, not which way it will go, so they belong next to the price
signals rather than instead of them. These are well known moves picked in hindsight, and the fast layers also fire
when nothing big follows (they are on for roughly 0.4-0.8 % of candles). The per-move data is in
`results/fast_detection_cases.csv`.

## Layout

```
user_data/    laid out exactly as it goes into freqtrade's user_data/:
  strategies/BTCGateMonitor.py   the live dry run monitor: connects the engine to freqtrade
  strategies/btcgate/            the package (regime, turbulence, flow, alerts, announcements, fast, oi, settings, ...)
                                 engine.py runs the monitor itself and has no freqtrade in it
  btcgate_config/                settings: btcgate.json (switches), btcgate_secret.json (keys)
  config_btcgate.json            an example bot config that loads them
btcgate       a link to user_data/strategies/btcgate, so `import btcgate` works from the repo root (tests, tools)
tools/        ledger_report.py, scores the forward test ledger
results/      the CSV files behind the numbers (results/demo is the original detector demo)
examples/     demo, exchange validation, Freqtrade example strategy
tests/        one test module per part: causality, turbulence, flow, fast, direction, OI, footprint, DVOL, calendar, risk,
              announcements, news, liquidations, scanner, book, calls, alerts, settings, Binance and engine
bench/        compute cost per pair
docs/         design notes and the strategy guide
```

## Quick start

```bash
pip install -r requirements.txt
python -m tests.test_turbulence   # needs the Freqtrade data tree
```

```python
from btcgate import BTCGateConfig, btcgate_compute_all

cfg = BTCGateConfig(turbulence=True, flow_crowd=True, flow_taker=True)
out = btcgate_compute_all(daily_df, cfg)  # daily OHLCV, optionally funding_8h, liq_long/liq_short, gls, taker_buy_volume
out[["btcgate_turb", "btcgate_trend", "btcgate_direction_score"]].tail()
```

## Exchanges

The labels come from the bot's own candles plus data that doesn't depend on the exchange, so BTCGate runs on any
futures exchange Freqtrade supports. Thresholds are relative to each coin's own history, so there is no per-exchange
tuning.

| exchange | status |
|---|---|
| Binance futures | validated (turbulence research 2021-26) |
| Bybit futures | validated (replicated on 50 more coins, the live monitor runs here) |
| other futures (OKX, Gate, Bitget, KuCoin, Hyperliquid and others) | supported, not validated |
| spot | not supported yet, because the monitor needs funding candles and spot has none |

| input | source | exchange |
|---|---|---|
| candles and volume | the bot's exchange | the bot's |
| funding history | the bot's exchange via ccxt | the bot's |
| open interest (fast OI) | Bybit or Binance public API, Binance data.vision archive for history | Bybit and Binance only |
| direction flows (liquidations, crowding, taker) | Coinalyze, the 5 biggest perpetual venues | independent |
| Hyperliquid archive | Hyperliquid API | independent |

The monitor warms up on 2450 candles per timeframe (25 days of 15 minute candles for fast volume, and Binance allows up
to 2494). The example strategy uses 1600. Exchanges with a short history, such as Kraken, take longer to warm up.

### Kaspa spot vs perpetual

Do spot and perpetual give the same labels? This was checked on Kaspa on Bybit, 2023-09 to 2026-09, against the
validated setup (perpetual volume plus funding).

| labels from | daily agreement | HIGH days overlap | HIGH days | big-move lift on HIGH days |
|---|---|---|---|---|
| Bybit perpetual with funding (reference) | 100 % | 100 % | 105 | 1.29x |
| Bybit spot with the perpetual's funding | 89.7 % | 75 % | 98 | 1.39x |
| Bybit spot, volume only | 84.6 % | 33 % | 50 | 1.36x |
| Bybit perpetual, volume only | 94.8 % | 52 % | 55 | 1.19x |
| Gate spot (one year only) | 85.7 % | 29 % | 16 | 0.98x |

Spot volume with the perpetual's funding tracks the perpetual labels well. Without funding, about half of the HIGH days
are lost. Gate spot volume barely matched. This is a single coin, so treat it as a hint. The plan for spot support is
spot volume plus the coin's perpetual funding. Coins without a perpetual would be volume only, which is not validated.

## Freqtrade monitor

Clone the repo next to freqtrade (anywhere outside it), then copy. The repo's `user_data/` is laid out exactly like
freqtrade's, so everything lands in the right place:

```
~/BTCGate/                  git clone https://github.com/baxr6/BTCGate
~/freqtrade/user_data/
  config_btcgate.json       bot config (add your exchange keys)
  btcgate_config/           settings, yours: never replaced by an update
    btcgate.json
    btcgate_secret.json
  strategies/
    BTCGateMonitor.py       code: replaced on every update
    btcgate/
  btcgate_*.sqlite          data the bot writes
```

```bash
git clone https://github.com/baxr6/BTCGate
BTCGate/install.sh /path/to/freqtrade          # the folder that holds user_data/
# update later: the same command after a pull
cd BTCGate && git pull && ./install.sh /path/to/freqtrade
```

`install.sh` always replaces the code (`user_data/strategies/BTCGateMonitor.py`, `btcgate/`), copies the settings files
only when you don't have them yet (your `btcgate.json` and keys are never overwritten), lists settings added since your
copy, and touches nothing outside `user_data/`. Then restart the bot that runs BTCGateMonitor.

Run it (dry run, no exchange keys needed). `config_btcgate_light.json` watches 30 coins instead of ~150, for a laptop
or small VPS:

```bash
freqtrade trade -c user_data/config_btcgate.json            # or config_btcgate_light.json
# docker (freqtrade's own compose file, user_data/ mounted as usual):
docker compose run -d --name btcgate freqtrade trade -c /freqtrade/user_data/config_btcgate.json
```

The first start loads ~2,450 candles of history per pair, 15-25 minutes for ~150 pairs (a few minutes for the light
config); the log says so, and prints `BTCGate ready` when the first loop runs.

Telegram (optional): create a bot with @BotFather, put its token in `btcgate_config/btcgate_secret.json`
(`"telegram_token"`), set `"alerts": {"enabled": true}` in `btcgate.json` and start the bot. Send your new bot any
message: with no chat id set yet it replies with yours. Put that in `"chat_id"`, restart, done. From then on it answers
only that chat.

No terminal: each [release](https://github.com/baxr6/BTCGate/releases) has two zips. Unzip `BTCGate-<version>-install.zip`
into the freqtrade folder once (it holds `user_data/`), and `BTCGate-<version>-update.zip` there for every update: it
only contains the code, so your settings stay. Don't copy the whole repo into freqtrade: its README, LICENSE and tests
would overwrite freqtrade's own files.

For your own strategy, start from `examples/freqtrade_btcgate_example.py` (5 minute timeframe, `BTCGateExample`). It puts
coin and BTC turbulence and trend, the FOMC flag and the announcement lock on every candle. It halves the stake while
the coin is HIGH or within 24 hours of an FOMC statement, and blocks new longs on a locked coin. It uses the same
config (`user_data/config_btcgate.json`) with `"strategy": "BTCGateExample"`.

### Using it in your own strategy

Every label is a plain function that takes candles and returns columns, so it can be called from any strategy's
`populate_indicators`. [docs/strategy_guide.md](docs/strategy_guide.md) lists the functions, what each one needs and
returns, and has a short example strategy.

The settings live in their own folder, `user_data/btcgate_config/` (the repo ships it ready to edit):
`btcgate.json` with one section per module, and `btcgate_secret.json` for anything secret (keep your filled-in copy out
of git, e.g. add `user_data/btcgate_config/` to your freqtrade repo's `.gitignore` or `.git/info/exclude`). Load them from any bot
config with `"add_config_files": ["btcgate_config/btcgate.json", "btcgate_config/btcgate_secret.json"]`, secret file
last. The defaults are in
`btcgate/settings.py` and the file only overrides them. A missing key keeps its default, an unknown key is logged, and
`"fast": false` switches a whole module off. The older flat keys in the bot config (`flow_taker`, `test_signals` and so
on) are still read for now.

| section | keys (default) | what it controls |
|---|---|---|
| `trend` | `enabled` (true) | trend and risk labels |
| `turbulence` | `enabled` (true), `rolling` (true) | daily turbulence, and rolling 24 hour turbulence every closed hour |
| `flow` | `liquidations`, `crowd`, `taker` (true), `oi` (false), `source` (`coinalyze` or `binance`), `coinalyze_exchanges` (the 5 largest perpetual venues), `funding_history` (true), `funding_history_days` (200) | direction inputs and the funding history download |
| `fast` | `enabled` (true), `vol_z` (3.0), `vol_days` (25), `oi` (true), `oi_z` (3.0), `oi_days` (30), `dir` (true) | fast volume (`btcgate_f_vol_z`, `btcgate_f_vol`, needs 15 minute candles) and fast OI (`btcgate_f_oi_z`, `btcgate_f_oi`, Bybit and Binance, snapshots stored in table `oi`, each candle uses the latest snapshot at or before its open). Results go to table `fast` (highest value per 15 minute window) and `fast_events` (switch-ons). `dir` adds `btcgate_f_dir` / `btcgate_f_dir_why` and `btcgate_f_warn` / `btcgate_f_warn_why`, using closed 1 hour candles of the coin and BTC for the slower context, and logs each call to `fast_events` |
| `announcements` | `enabled` (true), `poll_secs` (60), `upbit` (true), `hacks` (true, DeFiLlama every 15 minutes), `block_longs` (true), `block_shorts`, `exit_longs`, `exit_shorts` (false) | lock columns and table `announcements` (raw articles, kept). The first start pulls the history back to 2022 in the background. The block and exit switches are used by the example strategy |
| `source` | `signals` ("binance") | "binance": signals from the Binance twin (public candles with taker volume, funding, open interest in `btcgate_binance.sqlite`, synced every 5 minutes live, filled from data.vision for backtests); "exchange": the bot's own data. Trading always stays on the bot's exchange |
| `footprint` | `enabled` (true), `contested_cut` (0.0764), `forced` (true) | contested and forced columns. Taker volume comes from Binance's public futures candles (Bybit's have no buy/sell split) into table `taker`; forced also needs the fast OI feed and keeps 30 days of 5 minute OI. Backtests download the taker history from data.vision first |
| `liquidations` | `record` (true), `okx` (true), `gate` (true) | records Bybit's `allLiquidation` stream for the whitelist into table `liquidations` (bots on Bybit; side `Buy` = a long was liquidated, per Bybit's docs) and Binance's all-market `forceOrder` stream into `liquidations_binance` (with the Binance source; side `SELL` = a long was liquidated; Binance sends at most one per symbol per second). `okx` / `gate`: every OKX swap into `liquidations_okx` (side = the liquidated position, long / short) and every Gate USDT contract into `liquidations_gate` (side = the sign of Gate's size, meaning not yet verified); both in contracts, with each day's contract multipliers in `liq_contracts`. Recording starts as the bot starts, not at 'ready', so a restart loses only the minute or two it is down (liquidations are archived nowhere else) |
| `alerts` | `enabled` (false), `telegram_token`, `chat_id`, `coins` ([] = every watched pair), `signals` (`forced_dump`, `catchup`, `lock`; also `forced_squeeze`), `cooldown_min` (60), `keyboard` (button rows, default `[["/coin", "/watch", "/unwatch"], ["/watching", "/locks", "/help"]]`) | Telegram message when a signal fires on a watched coin, with what it means and how strong the evidence is. Put the token and chat id in a secret config file of your own. Risk information, not advice. Send the bot a coin name for its current reading (turbulence, trend, fast volume / OI, lock, last hour's liquidations on 4 exchanges, recent ledger calls); `/coin`, `/watch` and `/unwatch` show a coin picker (buttons), `/locks` lists locked coins, `/version` gives the running BTCGate version. It answers your own chat only |
| `calls` | `enabled` (true), `expire_hours` (24), `pending_hours` (4), `random_n` (50) | telegram `/call COIN long|short [entry] [stop X] [target Y] [#tag note]` logs your own call with a snapshot of the readings; scored against random entries on the same coin and day (`/close COIN` logs your exit; `/calls`, `/callstats`, table `calls`) |
| `dvol` | `enabled` (true), `currency` ("BTC"), `hours` (6), `jump` (0.05) | DVOL columns and table `dvol` (hourly, from Deribit's public API, history back to March 2021 in about 30 seconds, then new hours every 5 minutes) |
| `calendar` | `fomc` (true), `us_open` (true), `unlocks` (true), `unlock_min` (0.05) | FOMC, US open and unlock flag columns (the FOMC dates are in `btcgate/calendar.py` and need adding each year). Unlock schedules (about 370 DeFiLlama files) are refreshed once a day in the background into table `unlocks`; a backtest downloads them first, which takes a few minutes |
| `risk` | `enabled` (true) | `btcgate_risk_prob` column; needs `fast`, `dvol` and `calendar.us_open` on, else NaN |
| `efficacy` | `enabled` (true) | daily efficacy run, weekly status in table `efficacy` |
| `hl_archive` | `enabled` (true) | hourly Hyperliquid snapshot in table `hl_ctx` |
| `probes` | `enabled` (true) | 7 day probe trades on HIGH turbulence with a direction |
| `ledger` | `test_signals`, `test_trades` (false) | the forward test ledger (table `signals`, scored by `tools/ledger_report.py`) and dry trades that mirror it. Direction calls are logged under the tags `fdir_catchup` and `fdir_catchup_base`, the absorb warning as `fwarn_absorb` (scored, never test traded), and paper shorts 60 minutes after a Binance coin delisting or monitoring tag as `ann_short_delist` / `ann_short_tag` (fixed +15 % stop, no take profit, 24 h) |

The Coinalyze key never goes in `btcgate.json`. Either put `{"btcgate": {"flow": {"coinalyze_api_key": "..."}}}` in a
private file added to `add_config_files` after `btcgate.json`, or set the `COINALYZE_API_KEY` environment variable.

Everything is saved to `user_data/btcgate_monitor.sqlite`. Keep keys in the bot config, never in this repository.

### Announcement locks

The announcements come from public endpoints with no keys: the Binance CMS (catalog 161 for delistings, 49 for news
including monitoring tags) and Upbit trade notices. A lock turns on from the first candle that closes at least 60
seconds after the release time, since a one minute poll can't be faster, so a backtest never sees a lock earlier than
the live bot would. Delisting locks stay on. Monitoring tags and Upbit warnings stay on until the removal notice.

The monitor only logs locks (`BTCGate lock: PAIR tag since ...`). The example strategy acts on them per side, with
`"announcements": {"block_longs": true, "block_shorts": false, "exit_longs": false, "exit_shorts": false}` as the
defaults. An exit switch also stops new entries on that side, because Freqtrade skips an entry when the same candle has
an exit signal. The long exit fired on the first possible candle for 4 coins in 2026. Three of them kept falling and one
recovered, so it is off by default. Bybit delistings were tested and don't move the price, so they are not used.

To check the setup, run `python -m tests.test_announcements` (parser, timing and causality). Add `--live` to pull the
current locks.

Delisting notices from other exchanges are recorded as information, never as locks, because none of them has passed a
test yet: Bybit, KuCoin, Bitget, HTX, BitMart and Bitvavo notices (polled every 15 minutes, history back to 2022 where
the exchange keeps it; Bitget keeps about a month), plus Kraken markets switching to cancel-only. Product removals
(margin pairs, earn, lending, copy trading) and postponements are skipped. Gate has no public feed. The coin
scanner shows a recent notice next to the coin.

Exchange warning flags are read straight from the instrument lists every 15 minutes, so the coin always comes from the
exchange itself: Bybit spot ST warnings (`stTag`), Bybit perpetuals with a delivery (delisting) date, and MEXC ST
warnings (`st`). Each flag is recorded the first time it is seen; flags already set when recording starts are marked as
such. Settings: `"announcements": {"flags": true}`.

Exploit news: CoinDesk, Decrypt, Cointelegraph and rekt.news headlines (every 5 minutes) with exploit / hack / drained /
breach words are matched to coins by ticker, chain name or protocol name (DeFiLlama names; names that are ordinary words
only in capitals, big chains never by name). A fresh headline naming a coin in your pairlist or watch list is sent to
Telegram, and `/coin` and the scanner show it for 7 days. On 01/10 CoinDesk had the NEAR Intents exploit at 14:18 UTC;
DeFiLlama's hack list had it four hours later, filed under BSC. Information only: news never locks a coin. Settings:
`"announcements": {"exploit_news": true, "news_poll_secs": 300}`.

### Coin scanner

A Telegram post every 30 minutes with the coins that are new since the last one (each coin and label at most once a
day), and `/scan` for everything flagged now:

```
🔍 BTCGate scan — 2026-10-02 08:00 UTC — only new coins

🪙 QNT — 📌 IN YOUR PAIRLIST
  🚀 PUMP, ⚡ VOLATILE
  💰 $2426M vol (24h)
  ↳ +47.9 % in 24h
  ↳ 138 % high/low spread in 24h
  ↳ 📉 past pumps (2024-26): 69 % fell over the next week (avg -21 %), 31 % rose (avg +42 %)
  ↳ 📉 past swings like this (2024-26): 52 % fell over the next week (avg -23 %), 48 % rose (avg +26 %)
  ↳ ⚡ big-move risk 48 % in the next 4h (usual ~11 %)
  ↳ 🟢 leans up: it lagged BTC while BTC is rising, and buyers just stepped in with a volume spike
  ↳ 📊 7d move in the top 1 % for this coin, choppy / one spike (ER 0.21)
  ↳ big-move risk 48 % in the next 4h (usual ~11 %) ✅
```

| label | when |
|---|---|
| PUMP | +35 % or more in 24 h |
| VOLATILE | 24 h high / low spread of 55 % or more |
| SLOW_PUMP | +50 % or more over 7 days (not repeated when the same move is already a PUMP) |
| SLOW_BLEED | -20 % or worse over 7 days |
| APPROACHING | not in your pairlist yet, within 1.5x its last volume rank, and up 20+ places in a day |

The labels describe what happened; none of them predicts what comes next. In the 2026-10-02 test (Binance perps
2021-26, the coin against the whole market over the next 7 days, judged as in [docs/methodology.md](docs/methodology.md))
none of the five held up: PUMP and VOLATILE coins did lag the market in both later samples, but not in the first, so
they are not claimed.

Each entry then shows what followed such moves in 2024-26 on Binance perps, as plain history: the share that fell over
the next 7 days and their average fall, and the share that rose and their average rise (2021-23 looked different: a
pump was a coin flip then). After that come BTCGate's tested layers for the coin: the big-move risk (always, for pairs
the bot analyses), and the catch-up lean (🟢) or the absorb label (⚠️, information only) when either fired in the last
24 h. "No reliable follow-through (tested 2021-26)" shows only when none of these has anything to say. The size and
shape line ranks the 7 day move against the coin's own past year and gives the efficiency ratio of the last 7 daily
steps (near 1 steady, near 0 choppy or one spike).
A coin whose protocol hands at least 1 % of its market cap a year back to holders gets a 💸 line: the share per year
and the dollars per day over the last 30 days (DefiLlama "holders revenue": buybacks, burns or staking payouts, summed over
the protocol's parts, against the CoinGecko market cap; refreshed daily). On 2026-10-19: PUMP 20.6 %, BONK 21.0 %,
AERO 12.5 %, HYPE 5.0 % ($2.33M a day), UNI 2.6 %. Information only, not tested as a signal.

`/recovery` (and a daily post, once a day even across restarts) lists coins you could take off the blacklist: blocked by
a targeted entry (a short list of named coins, not a category like stocks, stablecoins, fiat, fan tokens, leveraged tokens
or a long junk list), trading at least the 24h volume of the quietest coin in your pairlist, with no lock and no delisting
notice on any recorded exchange in 30 days. Of those, only coins passing at least 6 of 8 checks are shown (daily RSI 45-68,
hourly RSI under 72, above hourly and daily EMA200, less than 40 % under the 60 day high, 4+ green days of 7, 7 day move
-5..+35 %, 24 h move -5..+15 %, closed candles): 8/8 = ✅ could come off, 6-7 = 🟡 close, needs review, with the failed
checks named. The checks describe; none of them predicted returns in our test. Your blacklist is
never changed. Settings: `"scanner": {"enabled": true, "every_minutes": 30, "recovery_hour_utc": 22, "buyback": true}`.

`/book` (and a row per bot every hour) says how many independent bets a bot's open trades behave like, the likely 24 h
swing of the book in dollars (one standard deviation, from 30 days of hourly prices) and what counting the trades as
independent would have said. Coins move together, so ten long alts are usually worth about two bets. With more than
three trades open it names the coins carrying most of the risk. A crash line gives the loss if the whole market moves
10 % / 15 % together against the book's net side (longs minus shorts), the case the normal-day swing understates. Information only: it never trades, blocks or resizes.

The monitor measures its own open trades. Bots that don't load BTCGate can be added and are read through their REST api,
read only (`GET /api/v1/status`). Give the bot's config file and container name and the login is read from that config
the way freqtrade loads it (`add_config_files` followed), so it lives in one place (a login set by environment
variable is not in the files: add `"password"` to that entry, in a secret config file):
`"book": {"bots": [{"name": "main", "config": "config_main.json", "host": "main_bot"}], "every_minutes": 60,
"max_swing_usd": 0, "min_bets": 0, "alert_hours": 6}`. A bot elsewhere: `{"name", "url", "user", "password"}`, with the
login in a secret config file. Optional alerts (0 = off): the likely swing above a dollar limit, or 6+ trades behaving
like fewer bets than you set.

Any strategy that loads BTCGate can measure its own book the same way (backtests too: pass the candle time and nothing
after it is used):

```python
from freqtrade.persistence import Trade
from btcgate.book import btcgate_book_closes, btcgate_book_own, btcgate_book_text

trades = Trade.get_open_trades()
st = btcgate_book_own(trades, btcgate_book_closes(self.dp, [t.pair for t in trades], self._book_px), current_time)
self.dp.send_msg(btcgate_book_text(self.config["bot_name"], st))  # st["eff"], st["sd"] for your own use
```

## License

[GPL-3.0](LICENSE). The ETF flow data in `results/etf_flows.csv` comes from TFTC under CC BY 4.0.
