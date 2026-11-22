# BTCGate help

This guide covers installing, running and using BTCGate day to day. The [README](../README.md) has the evidence behind
every module. [strategy_guide.md](strategy_guide.md) shows how to use the labels in your own strategy, and
[methodology.md](methodology.md) explains how each module was tested.

## Contents

1. [What BTCGate does](#what-btcgate-does)
2. [Install](#install)
3. [First start](#first-start)
4. [Telegram setup](#telegram-setup)
5. [Telegram commands](#telegram-commands)
6. [Alerts](#alerts)
7. [Reading a coin](#reading-a-coin)
8. [Scanner, recovery list and book](#scanner-recovery-list-and-book)
9. [Logging your own calls](#logging-your-own-calls)
10. [Settings](#settings)
11. [Using the labels in a strategy](#using-the-labels-in-a-strategy)
12. [Data files](#data-files)
13. [Updating](#updating)
14. [Checking the install](#checking-the-install)
15. [Troubleshooting](#troubleshooting)
16. [Questions](#questions)

## What BTCGate does

BTCGate labels market conditions for every coin a Freqtrade bot watches, and for BTC. It does not trade. The labels tell
you how big the next move is likely to be, whether exchange news is against a coin, and in a few tested cases which way
a coin leans. Use them to size down, protect or skip trades, not as entry signals.

Everything is calculated from closed candles only, so a backtest sees exactly what the live bot saw at the same time.

There are three ways to use it:

| way | what you get |
|---|---|
| The monitor bot (`BTCGateMonitor`) | a dry-run Freqtrade bot that computes every label for ~150 coins, records data, and sends Telegram alerts and replies |
| Your own strategy | the same labels as columns on your strategy's candles ([strategy_guide.md](strategy_guide.md)) |
| A dashboard | any tool that reads the monitor's database or uses `btcgate.engine` directly |

## Install

You need a working Freqtrade install (native or Docker) that trades futures. BTCGate runs on any futures exchange
Freqtrade supports. It has been validated on Binance and Bybit.

**With a terminal:**

```bash
git clone https://github.com/baxr6/BTCGate
BTCGate/install.sh /path/to/freqtrade      # the folder that holds user_data/
```

**Without a terminal:** download `BTCGate-<version>-install.zip` from the
[releases page](https://github.com/baxr6/BTCGate/releases) and unzip it into the Freqtrade folder (the one that holds
`user_data/`).

Either way, these files are added:

```
user_data/
  config_btcgate.json          bot config for the monitor (~150 coins)
  config_btcgate_light.json    the same for 30 coins, for a laptop or small VPS
  btcgate_config/
    btcgate.json               settings, one section per module
    btcgate_secret.json        keys (Telegram, Coinalyze)
  strategies/
    BTCGateMonitor.py          the monitor
    btcgate/                   the package
```

Do not copy the whole repository into Freqtrade: its README, LICENSE and tests would overwrite Freqtrade's own files.

## First start

```bash
freqtrade trade -c user_data/config_btcgate.json
# Docker, using Freqtrade's own compose file:
docker compose run -d --name btcgate freqtrade trade -c /freqtrade/user_data/config_btcgate.json
```

The monitor runs as a dry run and needs no exchange keys.

On the first start it loads about 2,450 candles of history per coin. This takes 15-25 minutes for ~150 coins, or a few
minutes with the light config. The log says when loading starts. When the first loop runs it prints:

```
BTCGate ready: 148 pairs, telegram on
```

Some data fills in the background after that: announcement history back to 2022, DVOL history (about 30 seconds) and
token unlock schedules (a few minutes). Labels that depend on that data stay empty until it arrives.

## Telegram setup

Telegram is optional. Without it, the monitor still computes and records everything.

1. In Telegram, message **@BotFather**, send `/newbot` and follow the steps. Copy the token it gives you.
2. Put the token in `user_data/btcgate_config/btcgate_secret.json` under `btcgate` → `alerts` → `telegram_token`.
3. In `btcgate.json`, set `"alerts": {"enabled": true}`.
4. Restart the monitor and send your new bot any message. With no chat id set, it replies with yours.
5. Put that number in `btcgate_secret.json` as `"chat_id"` and restart again.

From then on the bot answers only that chat. Anyone else who finds the bot gets no reply.

## Telegram commands

| command | what it does |
|---|---|
| `BTC`, `SOL`, ... (just the name) | the coin's current reading, see [Reading a coin](#reading-a-coin) |
| `/coin` | a coin picker (buttons) for the same reading |
| `/watch`, `/unwatch` | add or remove coins from your alert list |
| `/watching` | your alert list |
| `/locks` | coins locked right now and why |
| `/scan` | every coin flagged by the scanner now |
| `/recovery` | blacklisted coins that look tradable again |
| `/book` | each bot's open trades: how many independent bets they behave like, and the likely 24 h swing |
| `/call COIN long\|short [entry] [stop X] [target Y] [#tag note]` | log your own trade idea |
| `/close COIN` (or the call number) | log your exit at the current price |
| `/calls` | your open and recent calls |
| `/callstats` | your calls compared with random entries |
| `/version` | the running BTCGate version |
| `/help` | the command list |

Messages sent while the monitor is still warming up are answered once it is ready. A `/call` sent during warm-up keeps
the time you sent it.

## Alerts

An alert is sent when a signal fires on a coin in your alert list. If the list is empty, every coin the monitor watches
counts. Each coin and signal is sent at most once per cooldown (60 minutes by default).

| alert | what it means | strength of evidence |
|---|---|---|
| 🟢 forced dump | a sharp drop while positions were forced out (open interest draining); these tend to bounce within the hour | passed its pre-registered test; small edge, close to trading costs on its own |
| 🔴 forced squeeze | a sharp rise while shorts were forced out; these tend to fade within the hour | passed; small edge (off by default) |
| 🟢 catch-up | BTC is rising, the coin has lagged it, and this is its first volume spike in 24 h; leans up over the next days | up about 58-60 % of the time vs 50 % for the same coins without a spike; experimental, still scored forward in the ledger |
| ⛔ lock | exchange news against the coin: delisting, monitoring tag, Upbit warning or a hack | delistings, tags and hacks confirmed out of sample; Upbit warnings small sample |

The scanner, recovery list, book rows and exploit headlines are also sent as messages. They are described below.

Every alert is risk information, not advice. Choose which alerts you get with `alerts.signals` in `btcgate.json`.

## Reading a coin

Send a coin name (or use `/coin`) to get its current reading. Only coins in the monitor's pairlist can be read; a
`1000` prefix such as `1000PEPE` is optional.

```
🪙 SOL  142.37

🌡 Turbulence  🟢 calm daily · 🟡 elevated 24h
📈 Trend  🟢 up · lean ⚪ +0.12
📊 Volume  quiet (z +0.8) · OI normal (z +1.1)
🔒 Lock  ✅ none
💥 Liquidations 1h  longs $412,000 · shorts $96,500
📒 Ledger  catchup 09/10 ✅ +4.2% · dip-buy 07/10 ❌ -3.0%
```

| line | how to read it |
|---|---|
| Turbulence | calm / elevated / HIGH, daily and rolling 24 h. HIGH days have about 1.5x as many 15 %+ moves. It shows size, not direction |
| Trend | up / neutral / down: the daily trend, a description, not a forecast. The lean is the experimental direction score (-1 to +1); on 2024-26 history trades against it did slightly worse, too small to trade on its own (forward test until April 2027), so treat it lightly |
| Volume | SPIKE when the last 15 minutes of volume is unusual (z of 3 or more). A big move in the next 4 h is more likely, direction unknown |
| OI | BUILD-UP when open interest is rising unusually fast: leverage piling in. Adds to a volume spike |
| Lock | ✅ none, or ⛔ with the reason and start time |
| ⚠️ lines | information only: delisting notices from other exchanges, exchange warning flags and exploit headlines in the last 7 days |
| Liquidations 1h | longs and shorts forced out in the last hour, across the recorded exchanges |
| Ledger | the coin's last three forward-test signals: ✅ hit target, ❌ hit stop, ⏹ timed out after 24 h, ⏳ still open |

A rough guide: turbulence, volume and OI are about **size**, and the bigger they are the smaller a position should be. A
lock is about **staying out**. Catch-up is the one tested **direction** lean, and it is small.

## Scanner, recovery list and book

**Scanner.** Every 30 minutes the monitor posts coins that are newly flagged (each coin and label at most once a day).
`/scan` shows everything flagged now.

| label | when |
|---|---|
| PUMP | +35 % or more in 24 h |
| VOLATILE | 24 h high/low spread of 55 % or more |
| SLOW_PUMP | +50 % or more over 7 days |
| SLOW_BLEED | -20 % or worse over 7 days |
| APPROACHING | not in your pairlist yet, but climbing the volume ranking fast |

Each entry says what followed similar moves in 2024-26, then adds BTCGate's tested layers for that coin (big-move risk,
catch-up lean, and the absorb label, which is information only). The labels describe what happened. On their own, none of them predicted what came next.

A coin whose protocol hands at least 1 % of its market cap a year back to holders also gets a 💸 line: the share per
year and the dollars per day (buybacks, burns or staking payouts over the last 30 days, refreshed daily). Information
only, not tested as a signal. Turn it off with `"scanner": {"buyback": false}`.

**Recovery list.** `/recovery`, and a daily post, list coins on your blacklist that look tradable again. A coin only
appears if it was blocked by name (not by a category such as stablecoins or leveraged tokens), trades at least the
24 h volume of the quietest coin in your pairlist, and has had no lock or delisting notice in 30 days.

Each coin is then checked against 8 conditions: RSI ranges, EMA200, distance from the 60-day high, green days and
recent moves. ✅ means all 8 passed and 🟡 means 6-7 passed (the failed checks are named). Your blacklist is never
changed.

**Book.** `/book`, and a row per bot every hour, show how many independent bets a bot's open trades really are and the
likely 24 h swing of the book in dollars. Coins move together, so ten long altcoins usually behave like about two bets.
A crash line shows the loss if the whole market moved 10 % or 15 % against the book. To include other bots, add them
under `book.bots` (see [Settings](#settings)). Book information never trades, blocks or resizes anything.

## Logging your own calls

`/call SOL long 142.5 stop 136 target 155 #breakout retest` logs a trade idea with a snapshot of BTCGate's readings at
that moment. The entry price is optional and defaults to the current price. `/close SOL` logs your exit.

Calls expire after 24 hours if not closed. Each call is scored against 50 random entries on the same coin and day, so
`/callstats` shows whether your calls beat chance.

## Settings

Settings live in `user_data/btcgate_config/`:

- `btcgate.json` has one section per module. It only needs the keys you want to change, and the defaults are in
  `btcgate/settings.py`. A missing key keeps its default, an unknown key is logged, and `"fast": false` switches a whole
  module off.
- `btcgate_secret.json` holds the Telegram token, chat id and Coinalyze key. Keep it out of git.

Both files are loaded from the bot config through `"add_config_files"`, with the secret file last. Updates never replace
them.

Common changes:

```json
{
  "btcgate": {
    "alerts": {
      "enabled": true,
      "coins": ["BTC", "ETH", "SOL"],
      "signals": ["forced_dump", "catchup", "lock"],
      "cooldown_min": 120
    },
    "scanner": {"enabled": true, "every_minutes": 60, "recovery_hour_utc": 22, "buyback": true},
    "book": {
      "bots": [{"name": "main", "config": "config_main.json", "host": "main_bot"}],
      "max_swing_usd": 500
    },
    "liquidations": {"okx": false, "gate": false}
  }
}
```

To add another bot to `/book`, give its config file and container name and the login is read from that config. For a
bot on another machine, use `{"name", "url", "user", "password"}`, with the login in the secret file. Other bots are
only ever read (`GET /api/v1/status`).

The full list of sections and keys is in the README under
[Using it in your own strategy](../README.md#using-it-in-your-own-strategy). Restart the monitor after changing a
setting.

**Coinalyze key.** The direction-flow inputs (liquidations, crowding, taker flow from the five biggest perpetual venues)
need a free Coinalyze key. Put it in the secret file as `btcgate` → `flow` → `coinalyze_api_key`, or set the
`COINALYZE_API_KEY` environment variable. Without a key, those inputs stay empty and everything else works.

## Using the labels in a strategy

Every label is a plain function that takes candles and returns columns, so any strategy can call it from
`populate_indicators`. Start from `examples/freqtrade_btcgate_example.py` (`BTCGateExample`). It:

- halves the stake while the coin is HIGH or within 24 h of an FOMC statement
- blocks new longs on a locked coin

[strategy_guide.md](strategy_guide.md) has one worked example per module and a combined stake rule.

Two rules matter in a backtest:

- Give the strategy enough start-up candles. The monitor uses 2,450 and the example uses 1,600. With too few, the slow
  layers stay empty and the labels quietly do nothing.
- Backtests download some history on first use (taker volume, unlock schedules, Binance twin data). The first run of a
  new period is slower.

## Data files

Everything the monitor records is in `user_data/`:

| file | what is in it |
|---|---|
| `btcgate_monitor.sqlite` | labels, fast events, announcements, locks, liquidations, OI snapshots, DVOL, unlocks, calls, ledger signals, scanner rows |
| `btcgate_binance.sqlite` | the Binance twin: public candles with taker volume, funding and open interest |

Both use SQLite WAL mode. When you copy a database, copy its `-wal` and `-shm` files with it, or stop the bot first,
otherwise the copy can be missing recent data.

The liquidation recordings exist nowhere else, so keep a backup if you care about them.

## Updating

```bash
cd BTCGate && git pull && ./install.sh /path/to/freqtrade
```

Without a terminal, unzip `BTCGate-<version>-update.zip` into the Freqtrade folder. It only contains code, so your
settings stay.

`install.sh` always replaces the code, copies settings files only when you don't have them yet, and lists settings added
since your copy. Restart the monitor afterwards, then check the version with `/version` or in the log.

Each release's changes are in [CHANGELOG.md](../CHANGELOG.md).

## Checking the install

The tests are plain Python modules. Run them inside the same environment as Freqtrade:

```bash
python -m tests.test_settings          # settings load and merge
python -m tests.test_causality         # no label uses future candles
python -m tests.test_announcements     # parser and lock timing; add --live for current locks
python -m tests.test_engine            # engine matches freqtrade's merge
```

With Docker, prefix each command with `docker exec <container>` and run it from the repository folder mounted into the
container. Some tests need Freqtrade's data folder.

## Troubleshooting

| problem | likely cause and fix |
|---|---|
| No `BTCGate ready` after 30 minutes | still loading history; ~150 coins can take 25 minutes on a slow connection. Check the log is still printing data loads. Use the light config on small machines |
| Bot killed or restarting on a small machine | out of memory. Use `config_btcgate_light.json`, or give the container more memory |
| Telegram silent | `alerts.enabled` is false, the token or chat id is wrong, or the bot was not restarted after the change. Send `/version`: no reply means the bot is not reading messages |
| Bot replies with a chat id to every message | `chat_id` is not set yet; this is setup mode. Add it and restart |
| Same alert twice | the cooldown is kept in memory, so a restart starts it again |
| Direction columns empty | no Coinalyze key; see [Settings](#settings) |
| Fast OI empty | only Bybit and Binance provide OI; other exchanges leave it empty |
| Risk probability empty (NaN) | it needs `fast`, `dvol` and `calendar.us_open` switched on |
| Binance HTTP 418 or 429 in the log | Binance rate limit or a temporary IP ban. BTCGate pauses Binance calls during a ban and resumes by itself. Avoid restarting many bots at once, as they all backfill together |
| FOMC flag never on | the FOMC dates in `btcgate/calendar.py` run to the end of 2027 and need adding each year |
| A label in my strategy is always empty | too few start-up candles; see [Using the labels in a strategy](#using-the-labels-in-a-strategy) |
| Unknown key warning in the log | a misspelled or retired setting in `btcgate.json`; the default is used |

## Questions

**Does BTCGate trade?** No. The monitor is a dry run and places no orders. `test_trades` in the ledger section creates
dry trades only, to score signals.

**Can I use it on spot?** Not yet. The monitor needs funding candles, which spot markets don't have.

**Should I block entries when turbulence is HIGH?** The tests found that switching markets off halves the trades without
making the remaining trades better. Sizing down is the use the evidence supports.

**Why do some modules say experimental?** Experimental modules passed the first test but are still being scored forward
in the live signal ledger. A module is only marked confirmed once it has held on data it was not built on.

**Where do the numbers in the README come from?** The rules are fitted on 2021-23, checked once on 2024-25, and checked
again on coins never used to build them. See [methodology.md](methodology.md).
