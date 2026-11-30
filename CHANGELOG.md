# Changelog

## v2.40.4 (2026-11-30) live worker cpu, read cache for the stores

- live mode keeps the last loaded candles (per pair and timeframe), open interest and funding (per pair) in memory.
  Each 5m pass now reads only from the third newest cached row on, instead of re-reading and re-parsing the whole
  window (10 to 800 days) about 7 times per coin. A count of the older rows catches a sync that filled a gap further
  back, and then the whole window is read again. Same frames back as the uncached loaders, row for row
- backtests read the stores exactly as before
- new test tests/test_reads.py

## v2.40.3 (2026-11-29) live worker cpu: open interest index, lighter candle sync

- table oi gets an index on (pair, date). Its key is (date, pair), so every per-coin load scanned all coins' rows since
  the start date (31 days x ~460 coins). Same rows back, about 7x faster. An older store gets the index on its next
  open interest sync (a few seconds, once)
- btcgate_bn_sync asks the store for the count and newest date only instead of loading the whole window of candles
  every 5m step. Same fetch start for all 1,824 stored pair / timeframe series, 9x faster
- on 153 coins the live worker went from 67 % to 25 % of one core, and the 5m pass from 166-224 s to 99-109 s
- new test tests/test_oi_store.py

## 2026-11-16 docs: direction status, core64 on history (docs only, no version change)

- README and HELP: the direction score no longer says "faded in 2025-26". On 2021-26 history (81 coins, every
  coin-day, long and short, 2 ATR barriers) trades against it did 0.055 R a day worse in 2024-25 (t 2.69) and 0.056 in
  2026 (t 1.86), with nothing in 2021-23 (t 0.66). Too small to trade alone; on forward test as ledger rule R5
- core64 checked against its own history: the live monitor computes the rule as written (90.5 % of live signals match
  it on the stored candles), and on 2021-26 (125 Binance perps, same scoring) it did worse than random longs on the same
  day in every year, -0.04 to -0.10 R a day (t -2.5 to -5.0). It never had an edge; it stays a plain test host for the
  ledger rules, not a strategy

## 2026-11-16 ledger report: R5 against coin direction (tool only, no version change)

- new pre-registered rule R5: every tag pooled, a trade against the coin's direction state vs the rest, in barrier
  units, scored only on trades from 2026-11-17. Pass at review (2027-04-16 or 150 market days): day edge > 0, Newey-West
  t >= 2, both halves > 0
- why: on the live ledger R4 also worked on the random trades (+0.165 R), so the state may matter for any entry. On
  history (81 coins, every coin-day, long and short, 2 ATR barriers) it held in 2024-25 (+0.055 R a day, t 2.69) and
  2026 (+0.056, t 1.86) but not 2021-23 (+0.010, t 0.66). The rule starts its own clock; the earlier live days do not count
- the gap is about 0.002 % of price per trade, far below fees: a tilt for trades taken anyway, not a signal on its own

## 2026-11-16 ledger report: barrier units (tool only, no version change)

- trades are scored with stop and target at 2 ATR, so in % of price a coin with twice the ATR wins and loses twice as
  much. A rule that only removes volatile coins could pass with no real edge (R1 on core64: +0.39 % per trade, 0.000 in
  barrier units). Every rule is now also scored in barrier units, R = result / (2 ATR): +1 is a target, -1 a stop
- the rules' random control now uses random trades on the same side as the tag. It mixed long and short before
- new column "weeks +": weeks with a positive edge, out of weeks with both groups (information only)
- the two worst-5 % columns are dropped to make room. The pre-registered rules and their pass bars are unchanged

## v2.40.2 (2026-11-15) readable variable names

- short local names (t, r, c, k, p, ...) across the package, tools and tests renamed to what they hold (trade, row, coin,
  key, pair, ...). Public functions, settings, columns and messages are unchanged
- no behaviour change: every test module gives the same result as before and the demo replay output is identical. The
  numba-compiled helpers recompile once on first use

## v2.40.1 (2026-11-06) absorb label: information only

- the coin scan and Telegram line for absorb no longer says "careful buying". It now reads "absorb (information only,
  failed its test)", in line with the first ledger review. README and HELP say the same
- ledger report review dates: core64, breakdown and random reviewed 2026-11-06; absorb failed; the catch-up lean is
  reviewed on 2026-12-28 or at 30 crypto calls counted from v2.40 (2026-10-19), whichever comes first. Calls before
  v2.40 included stock perps, which the rule no longer covers
- no change in signals, labels or ledger scoring

## 2026-11-06 first ledger review (docs only, no version change)

- absorb warning marked failed. In the forward ledger (40 market days, 140 test trades) its direction looked right but
  the trades lost, -1.32 %/day against random shorts on the same day. On 2021-26 (5,813 warnings, 153 coins) no stop or
  hold beat random shorts taken at the same time, and blocking longs on it cost profit. It fires on falling market
  days rather than picking the weaker coin. `btcgate_f_warn` stays as an information label; nothing acts on it
- pre-registered regime rules: R1 and R3 pass (R1 fading, edge +0.29 from +0.47), R4 fails, R2 untested (BTC never
  in its high state). core64 and breakdown are no better than random trades on the same side
- catch-up lean: 10 calls in 40 days, none since 16 October (BTC below its 50 day mean since 24 October). Not
  reviewable yet; next look December 2026
- no change in the monitor, signals, labels or ledger

## v2.40.0 (2026-10-19) catch-up: crypto only

- the catch-up lean (and catch-up base) no longer fires on stock, ETF, commodity or FX perps. It is a crypto rotation
  rule (money moving from BTC into lagging coins) and was only ever tested on crypto; in the forward ledger 6 of the
  first 10 calls were stock perps (KLAC, NVDA, VST, SOXS). Which perps are not crypto comes from the exchanges' own
  lists (Binance `underlyingType`, Bybit `symbolType`), refreshed every few hours (`btcgate_tradfi`)
- the absorb warning and every other label are unchanged

## 2026-10-19 ledger report: same-side random (tool only, no version change)

- `tools/ledger_report.py` compared every tag with all random signals, half long and half short. core64 is long only,
  so a bad week for longs made it look worse than random. Each trade is now compared with random trades on the same
  side and the same market day
- two tables by market day: the 24 h move against BTC, and the trade's actual result (stop, target or 24 h). The
  pre-registered rules and their pass bars are unchanged
- no change in the monitor, signals, labels or ledger

## v2.39.0 (2026-10-19) scanner: holder revenue

- the coin scan has a new 💸 line for coins whose protocol hands at least 1 % of its market cap a year back to holders:
  the share per year and the dollars per day (DefiLlama holders revenue over the last 30 days, summed over the
  protocol's parts, e.g. Hyperliquid perps + spot, against the CoinGecko market cap). Refreshed once a day (new
  `btcgate/buyback.py`, table `buyback`). Switch: `"scanner": {"buyback": false}`
- information only: not tested as a signal, nothing blocks or sizes on it. The figure mixes buybacks with staking
  payouts, which do not buy the coin on the market
- no change in signals, labels or ledger. New check in `tests/test_scanner.py`

## v2.38.0 (2026-10-11) scanner and recovery as data

- the coin scan and the recovery list also come as rows (`btcgate_scan_rows`, `btcgate_recovery_rows`): coin, labels,
  moves, volume rank and the checks, for a page or another runner. The Telegram messages are built from the same rows,
  so they read exactly as before
- a runner can say which pairs are "your pairlist" for the scanner (`pairlist()` on its feed, default the whitelist)
  and answer `/book` itself (`book_report()`), e.g. a dashboard reading several bots
- no change in signals, labels or ledger. New check in `tests/test_scanner.py`

## v2.37.0 (2026-10-10) the monitor's engine runs without freqtrade

- everything the monitor does (labels, recorders, ledger signals, alerts, telegram commands) moved out of the freqtrade
  strategy into `btcgate/engine.py`, which has no freqtrade in it. A runner hands it a feed (pairs, candles, tickers,
  where to keep its data) and calls it once per loop and per pair. `BTCGateMonitor.py` is now that runner for freqtrade
  (2,070 -> 212 lines); other runners can drive the same code
- no change in behaviour. Checked by running the old and the new monitor side by side on the same candles (8 pairs,
  96 five-minute steps): all 768 frames identical in every column (61), every database table identical, including the
  ledger signals and fast events written during the run. The informative merge freqtrade did is now in the engine:
  identical to freqtrade's on 40 random cases (new `tests/test_engine.py`)
- `btcgate_book_closes` takes the feed instead of freqtrade's data provider

## v2.36.0 (2026-10-04) hack lock: the protocol's own token

- a hacked protocol that has its own token now locks that token for 7 days from the next UTC day, on any chain (new
  archive source `defillama_hack_own`). Tested with the chain lock and validated the same way (+7 days -6.5 % vs
  -2.1 % on the 2024-25 holdout, -7.7 % vs -1.9 % on 94 coins not used to build it) but had not been switched on.
  It catches hacks filed under a big chain: NEAR Intents (01/10) is listed under BSC, so the chain lock skipped it;
  NEAR is now locked 02/10 - 09/10. The first poll after the update archives the whole list (79 own-token locks in 2026).

## v2.35.1 (2026-10-04) exploit news: title-case protocol names

- a protocol name whose first word is an ordinary word now also matches in title case: "Near Intents Hacked" (Decrypt
  writes headlines in title case) is tagged NEAR like "NEAR Intents". A lone ordinary word ("Near", "Core", "Story")
  still only matches in capitals. Replayed on the 18 archived exploit headlines: 1 change, the missed Near Intents one.

## v2.35.0 (2026-10-03) /book crash line

- each book now says what it loses if the whole market moves 10 % / 15 % together against its net side (longs minus
  shorts). On crash days coins move almost as one (exchange portfolio margin stresses the same way), so this is the
  number the normal-day swing understates.

## v2.34.2 (2026-10-03) /book wording

- a book without shorts said "short $-0". Fixed.

## v2.34.1 (2026-10-03) /book from the bot's own trades

- the monitor's own open trades come first in `/book`, read in-process, no login needed.
- bots that don't load BTCGate: `{"name", "config", "host"}` reads the api login from that bot's own config files (the
  way freqtrade loads them), so passwords are not copied; a login set by environment variable goes in the entry;
  `{"url", "user", "password"}` still works.
- any strategy that loads BTCGate can measure its own book: `btcgate_book_own` + `btcgate_book_closes` (README).
- open trades are read in the bot's main loop; the background thread only uses that snapshot.

## v2.34.0 (2026-10-03) book concentration

- `/book`: each bot's open trades (read only through its REST api) as independent bets, the likely 24 h swing in dollars,
  the swing if trades were independent, and the coins carrying most of the risk. A row per bot every hour, optional alerts
  (swing above a dollar limit, or 6+ trades behaving like fewer bets than set). Information only.
- validated before release on random books of 2-12 coins, 2021-25, both halves: the covariance forecast beats counting
  trades as independent in every case and is calibrated; 12 long alts behave like 1.7-2.0 bets.

## v2.33.2 (2026-10-03) scanner: pairlist rank and APPROACHING

- "your pairlist ends at #N" was the worst volume rank of any whitelisted pair, so one pair with a missing or stale ticker
  volume set it alone (03/10 13:24 UTC: #463 for a Bybit pairlist ending near #229). That also stretched APPROACHING to
  1.5x that rank, and coins with $0.1M volume (SQD, EWJ, CAT, SSPC) were posted. The rank is now the pairlist's 95th
  percentile rank.
- APPROACHING also needs at least half the 24h volume of the coin at the pairlist's last rank.

## v2.33.1 (2026-10-02) /callstats on pandas 3

- /callstats failed with ValueError after the freqtrade 2026.9 image (pandas 3): call times are stored with and without
  fractions of a second, and pandas 3 no longer mixes the two unless told they are ISO 8601. Fixed.

## v2.33.0 (2026-10-02) exchange warning flags, exploit news

- warning flags from the exchanges' instrument lists: Bybit spot ST (`stTag`), Bybit perpetual delivery dates, MEXC ST.
  The coin comes from the api (Bybit's delisting titles name no coin, so SCOR / AGI were never tagged before).
- exploit news: CoinDesk, Decrypt, Cointelegraph, rekt.news headlines matched to coins by ticker, chain or protocol
  name; Telegram for pairlist / watched coins, shown on /coin and the scanner for 7 days. 01/10 NEAR Intents: CoinDesk
  14:18 UTC vs DeFiLlama 18:11 (filed under BSC).
- both information only: neither can lock a coin. /recovery skips coins with an ST warning or exploit news.

## v2.32.0 (2026-10-02) recovery list you can act on

- `/recovery` only lists coins blocked by a targeted blacklist entry (a short list of named coins), never categories
  (stocks, stablecoins, fiat, fan tokens, leveraged tokens, long junk lists), and only when they trade at least the 24h
  volume of the quietest coin in your pairlist (was: volume rank inside the pairlist's last rank, which let $0.1M coins in).
- only coins passing at least 6 of the 8 checks are listed: 8/8 ✅ could come off, 6-7 🟡 close, needs review. Each on its
  own lines with volume, 7 and 30 day moves and the failed checks in plain words.
- the daily post goes out once a day even across restarts (it re-posted after every restart).

## v2.31.2 (2026-10-02) scan post layout

- coin name (bold) and pairlist status on the first line, labels and 24h volume each on their own line.

## v2.31.1 (2026-10-02) long telegram messages

- messages over telegram's 4096 characters (a long /recovery list) are sent in parts split at line breaks; before,
  telegram refused them and nothing arrived.

## v2.31.0 (2026-10-02) scanner labels say what followed them

- each label gets a line with what followed it in 2024-26 (binance perps, next 7 days): e.g. pumps 69 % fell (avg -21 %),
  31 % rose (avg +42 %). Replaces 'no reliable follow-through', which now only shows when nothing is known.

## v2.30.0 (2026-10-02) scanner shows what BTCGate knows

- each scanned coin carries the tested layers: ⚡ big-move risk (always, was only at 40 % or more), 🟢 the fast direction
  lean (catch-up) and ⚠️ absorb when either fired in the last 24 h. "No reliable follow-through" only when none of them
  has anything to say; it no longer repeats on every label line.

## v2.29.1 (2026-10-02) scanner message layout

- scan post: one emoji per label (🚀 PUMP, ⚡ VOLATILE, 📈 SLOW_PUMP, 📉 SLOW_BLEED, 👀 APPROACHING), 📌 for coins in
  your pairlist, a blank line between coins. Text unchanged.

## v2.29.0 (2026-10-02) coin scanner, delisting notices from 6 more exchanges

- coin scanner: Telegram post every 30 minutes with coins new since the last one (PUMP, VOLATILE, SLOW_PUMP,
  SLOW_BLEED, APPROACHING your pairlist), each with what followed such moves in 2021-26 or "no reliable follow-through",
  plus size / shape, big-move risk, locks, unlocks and delisting notices. `/scan` shows everything flagged now.
- `/recovery` and a daily post: blacklisted coins that would make your pairlist again, with 8 checks as facts. The
  blacklist is never changed.
- tested first (Binance perps 2021-26, 220 coins, 7 day return vs the market): none of the five labels or eight
  recovery checks passed, so every label shows "no reliable follow-through" and no recovery score is given.
- delisting notices recorded from Bybit, KuCoin, Bitget, HTX, BitMart and Bitvavo, plus Kraken cancel-only markets, as
  information only (no locks: untested).

## v2.28.3 (2026-10-01) late calls priced on your exchange

- a `/call` or `/close` read late takes that minute's 1m close from the bot's own exchange (Bybit or Binance), not
  always Binance, so it matches the price on your screen (01/10: HYPE 05:34 was 89.02 on Bybit, 88.999 on Binance).

## v2.28.2 (2026-10-01) /close

- telegram `/close COIN` (or `/close 3` by call number) logs your exit at that moment's price (a late read keeps your
  send time and that minute's price). The call is scored to your exit, unless its stop or target was hit first, and the
  random baseline holds its entries for the same length of time. A call whose entry was never reached is cancelled.
  Table `calls` gains `user_exit` / `user_exit_at` (added on start to an existing table).

## v2.28.1 (2026-10-01) telegram from boot

- the telegram commands start as the bot starts instead of at 'BTCGate ready' ~20 min later, so `/call` works right
  after a restart (logged at the exchange price; the readings snapshot is empty until the coin is analysed, and the
  reply says so).
- a `/call` read late (sent while the bot was warming up) keeps the time you sent it and the price at that minute
  (Binance 1m close), instead of the time and price when the bot read it.

## v2.28.0 (2026-10-01) your own calls, scored

- telegram `/call COIN long|short [entry] [stop X] [target Y] [#tag note]` logs your own trade idea with a snapshot of
  every BTCGate reading for that coin at that moment. Without an entry it is at the market price; with one it waits up
  to 4 h for price to touch it. Each call is scored automatically every loop: target, stop (both in one candle = stop)
  or 24 h time-out, return, R, best / worst point, 1 h and 4 h returns, and the same side / stop / target entered at 50
  random times on the same coin and day. `/calls` lists open and recent calls; `/callstats` shows your edge over
  random entries per call, a t-stat by day, and a split by #tag. Table `calls`, settings `calls`.
- why: a discretionary read can be a real edge or hindsight; only calls logged before the outcome and scored against
  random entries can tell (a t of 2 or more over 20+ days is the bar, docs/methodology.md).

## v2.27.1 (2026-10-01) source check retries

- a pair's signal source (Binance twin or the bot's exchange) is no longer cached for an hour when Binance's symbol list
  could not be fetched (startup burst, rate guard): it is decided again next loop. On 01/10 BTC landed on the exchange
  fallback right after a restart, whose open interest was stale, so its OI columns were empty for up to an hour.

## v2.27.0 (2026-10-01) risk probability and open interest change columns

- `btcgate_risk_prob` (btcgate/risk.py): chance of a 4 h move >= 3x the coin's usual 4 h move, from 1 h and 24 h volatility
  of 15m candles (vs the coin's own last 30 days), the fast volume z, the DVOL 6 h change and the US-open hour. Logistic,
  weights fitted on major15 2021-23 and frozen; on major15 2024-26 / 15 unseen alts: ROC-AUC 0.716 / 0.704 vs 0.705 /
  0.695 for volatility alone, Diebold-Mariano t 8.6 / 10.6. A risk number for sizing, not a direction. Settings `risk`.
- `btcgate_oi_pct` / `btcgate_oi_ext` (btcgate_oi_change): the last 5 min of open interest change as a percentile of the
  coin's previous 30 days. Information only: both tails come before bigger moves (~2x raw, 1.2-1.4x after matching); it
  adds nothing to the risk probability.
- research and checks: lab orderflow/risk_live.py (built with these functions), tests/test_risk.py (causal, in range).

## v2.26.5 (2026-10-01) liquidations recorded from the start

- the liquidation recorders (binance, okx, gate: all symbols; bybit: the last run's pairs from table daily) start in
  bot_start instead of at 'BTCGate ready' ~20 min later. Liquidations are not archived anywhere, so each restart used to
  lose ~20 min on all four exchanges (8 holes on 30/09). Bybit switches to the live pairlist at the first loop; on a
  first start (no table daily yet) it joins then.

## v2.26.4 (2026-10-01) memory fix + review fixes

- the monitor caps glibc at 2 malloc arenas and returns freed heap to the OS every loop: nexusforge was OOM-killed
  4 times on 30/09, RSS climbing ~75 MB/min from `ready` with ~15 threads doing pandas work.
- `BTCGate memory` log line every 10 min: RSS, python object count and the types that grew (flat objects with
  climbing RSS = fragmentation, climbing objects = a real leak). Live result: RSS flat 1.63-1.66 GB and objects flat
  ~3.55 M for 75 min after `ready` (was 2-3 GB and climbing): it was fragmentation.
- per-pair caches (daily / rolling frames, source, funding seed, live signals) drop coins that left the pairlist, every
  10 min: with a rotating volume pairlist they grew without limit.
- feeder: a failed Coinalyze fetch no longer wipes the last flow data and marks the day done (every coin's daily row was
  then rewritten with empty flow until the next day); it keeps the last data and retries after 1 h.
- sqlite: WAL journal + 30 s busy timeout on every connection (btcgate_db). ~10 threads share btcgate_monitor.sqlite;
  with the default journal a reader blocked the writer and after 5 s liquidation batches were lost ("database is
  locked"). Copies of a live db must include its -wal file (tools/ledger_report.py already does) or use sqlite backup.

## v2.26.2 (2026-09-30) keep flow on restart

- daily table: until the feeder's first flow refresh after a start, rows are only added, never replaced. A restart
  recomputes each coin before the Coinalyze data is back and used to overwrite the stored day with empty flow
  (28/09: all 166 pairs lost liq_imb / crowd_z / taker_z; 29/09 again until the fetch finished ~65 min later).

## v2.26.1 (2026-09-30) telegram /version, ledger coin-age split

- telegram `/version` (or plain `version`) replies with the running BTCGate version; before, `version` was read as a
  coin name ("VERSION: not tracked").
- `tools/ledger_report.py`: coin-age split. R3 / R4 re-scored on coins with 200+ days of history only (newer coins have no
  coin trend, so those rules always keep them), plus each tag split newer vs 200+ days. Rules unchanged.

## v2.26.0 (2026-09-30) easier first setup

- telegram setup mode: with a token but no chat id, the bot replies to any message with that person's own chat id (once
  per chat, nothing else), so nobody has to dig through getUpdates JSON. The secret template ships empty.
- start-up log: says freqtrade is loading history and how long it takes, and logs `BTCGate ready` (pairs, telegram
  state) when the first loop runs.
- `user_data/config_btcgate_light.json`: 30 coins for small machines (installed alongside the full config).
- README: docker run command, telegram setup steps, light config.

## v2.25.0 (2026-09-30) one-command install, nicer telegram

- `install.sh /path/to/freqtrade`: install and update in one command. Replaces the code, copies settings only when
  missing, lists settings added since your copy, never touches anything outside `user_data/`.
- release zips for no-terminal installs (`tools/build_release.sh`): `-install.zip` (all of `user_data/`) and
  `-update.zip` (code only).
- telegram: coin replies and alerts are formatted (bold labels, 🟢 / 🟡 / 🔴 states, ✅ / ❌ / ⏳ ledger outcomes,
  `dip-buy` instead of `core64`); a missing value shows `n/a` instead of `None`.

## v2.24.4 (2026-09-30) repo mirrors the install

- the code moved into `user_data/strategies/` (`BTCGateMonitor.py`, `btcgate/`), so the repo's `user_data/` is laid out
  exactly as the install. `btcgate` at the repo root is a link to it, so `import btcgate` (tests, tools, pip) still
  works. README install: a layout diagram, first install and update commands.

## v2.24.3 (2026-09-30) user_data layout

- the repo's `user_data/` now mirrors freqtrade's: `user_data/config_btcgate.json` (was `examples/config_example.json`),
  `user_data/btcgate_config/btcgate.json` and `btcgate_secret.json` (were in `examples/`). Install is one copy with
  `cp -rn`, which never overwrites settings you already have; `examples/` keeps the example strategies only.

## v2.24.2 (2026-09-30) settings folder, keyboard setting

- settings in one folder, `user_data/btcgate_config/`: `btcgate.json` plus `btcgate_secret.json` for keys (new
  `examples/btcgate_secret.json`). README install steps and `examples/config_example.json` load both from there.
- `examples/btcgate.json` shows the `alerts` section (off) and the OKX / Gate liquidation switches.
- `alerts.keyboard`: the bot's button rows are a setting now (default unchanged).

## v2.24.1 (2026-09-30) buttons

- the alerts bot's replies carry a command keyboard (/coin, /watch, /unwatch, /watching, /locks, /help). /coin, /watch
  and /unwatch without a coin show a picker like freqtrade's /forceenter: one button per coin, 60 a page with more / back.
  Button taps are answered from your own chat only, like typed messages.

## v2.24.0 (2026-09-30) ask the alerts bot

- the alerts bot answers: send a coin name and it replies with that coin's current reading (daily / 24 h turbulence,
  trend, direction score, fast volume and open interest, lock, the last hour's long / short liquidations across
  Binance, Bybit, OKX and Gate, last ledger calls). `/watch COIN`, `/unwatch COIN` (kept across restarts),
  `/watching`, `/locks`, `/help`. Only your own chat id gets answers. `BTCGateCommands` in `btcgate/alerts.py`.

## v2.23.0 (2026-09-30) telegram alerts

- `alerts` settings section (off by default): a Telegram message when a forced dump / squeeze, a catch-up call or a new
  announcement / hack lock fires on a coin in your watch list. Each message says what the signal means and how strong
  its evidence is, at most one per coin and signal per `cooldown_min`. Sending runs in the background and never stops
  the bot. `btcgate/alerts.py`, `tests/test_alerts.py`.

## v2.22.0 (2026-09-29) okx delisting paper short

- announcements: OKX delisting notices polled with the others (source `okx_delist`). Spot coin delistings become
  events of kind `okx_delist`, used only by a new paper tag `ann_short_okx_delist` (30 minutes after, +15 % stop, 24 h).
  Not a lock. Tested on OKX spot delistings of coins that also trade on Binance: +4.2 % over 24 h, 79 % win, but only
  19 events against a pre-set minimum of 20, so it is recorded forward. Bybit's delistings of such coins showed
  nothing (spot -0.9 %, perpetual contracts +0.05 %) and are not used. `btcgate_ann_sync(..., okx=True)`.

## v2.21.0 (2026-09-29) okx + gate liquidation recorders

- liquidation recorder: two more all-market public streams, OKX `liquidation-orders` (every swap) into
  `liquidations_okx` and Gate `futures.public_liquidates` (every USDT contract) into `liquidations_gate`, so a flush can
  later be measured across the four biggest venues, not just Binance (which reports at most one per symbol per second)
  and Bybit. Sizes are in contracts; each day's multipliers go to `liq_contracts`. Settings `liquidations.okx` /
  `liquidations.gate` (default on). Recording only, nothing reads them yet.
- public API calls send their own user agent (OKX refuses Python's default with 403).

## v2.20.6 (2026-09-29) delisting short at 30 minutes

- `ann_short_delist` now enters 30 minutes after a Binance coin delisting (was 60). Every coin delisting since
  September 2023 priced from Binance's archive (64 with a perpetual): delays from 10 to 95 minutes all return about
  +5 to +6 % over 24 h; in 2026 (34 events) 30 minutes did best, +5.4 % with a 65 % win rate. `ann_short_tag` stays
  at 60 minutes (not re-tested).

## v2.20.5 (2026-09-29) readme
- README opens with one table per group (risk and size, locks, direction): what each module does, its tested effect,
  its status, and how it was verified

## v2.20.4 (2026-09-29) binance rate guard
- every binance call goes through one rate guard per process: a request-weight budget of 900 a minute (binance allows
  2400 per IP, several bots share one IP), and after a 429 / 418 no binance call is made until the time binance gives
  ("banned until ...", Retry-After, at least 2 minutes). before, each failed call was retried 4 times, which kept an IP
  ban going: two bots backfilling ~140 pairs after restarts got this IP banned
- kline syncs ask only for the candles they need (a 1-candle update costs weight 1 instead of 10)
- tests/test_binance_guard.py (no network)

## v2.20.3 (2026-09-29) strategy version
- BTCGateMonitor reports its version (`BTCGateMonitor 2.20.3`) in the heartbeat and FreqUI

## v2.20.2 (2026-09-29) fixes: open file handles, contract removals; paper test of announcement shorts
- ledger + dry test trades: new tags `ann_short_delist` and `ann_short_tag`. 60 minutes after a Binance coin
  delisting or monitoring tag for a whitelisted coin, a short on the bot's exchange with a fixed +15 % stop, no take
  profit, out after 24 h. research (lab, 5 angles, the coin-delisting filter found after one of them, so a lead not a
  proof): 24 h short +6.5 % (2022-23, n 19) and +8.6 % (2024-25, n 34), squeezes >= 10 % in 9-16 % of cases; 2026
  mostly tags, +2.3 % n.s. test trades are $10 dry runs, nothing live
- every sqlite connection is now closed (`btcgate/db.py`, `btcgate_db`). `with sqlite3.connect(...)` only commits and
  leaves the file open until garbage collection; since 2.19 the monitor opens its stores per pair and candle from
  several threads, and a live bot hit the 1024 open-file limit ("Too many open files", about 40 errors an hour,
  some candles lost their fast / footprint columns and some exchange calls failed). tests/test_binance.py checks
  that 1000 opens leave no handles behind
- announcement locks: only "Binance Will Delist <coins>" is a coin delisting. "Binance Futures Will Delist ...
  Contract" removes one futures contract while the coin keeps trading (92 of 186 notices 2022-26, with no delisting
  move) and no longer locks the coin

## v2.20.1 (2026-09-28) example settings
- examples/btcgate.json lists every section and its default again (source, footprint, liquidations, dvol, the
  calendar flags and announcements.hacks were missing). generated from btcgate/settings.py and checked to load with
  no unknown keys

## v2.20.0 (2026-09-28) signals measured on Binance, trading anywhere
- setting `source.signals` ("binance" default, or "exchange"): every per-coin signal (daily / rolling turbulence,
  trend, funding, fast volume, fast OI, direction and absorb, contested, forced) is computed from the pair's Binance
  usd-m twin and joined to the bot's candles by time. the research was done on Binance data, and Binance volume
  predicted Bybit prices better than Bybit's own (the Bybit-sourced catchup was 51 % right in 2026 vs 58-60 %).
  trading, test trades, probes and ledger outcomes stay on the bot's exchange
- `btcgate/binance.py`: public candles (with taker buy volume), funding and open interest in
  `btcgate_binance.sqlite`. live: the closed 5m bar for every pair at each 5 minute step, 15m / 1h / 1d / funding in
  the background; backtests fill from data.vision. bybit names are mapped (SHIB1000 -> 1000SHIB); pairs Binance
  does not list fall back to the bot's exchange
- ledger: new column `src` (binance / exchange) on every signal; the report splits by source, scores contested and
  forced at their own horizons (4 h move; 60 min / 4 h fade) and prints the fixed outcome rules. scoring by market day
- liquidations: Binance's all-market `forceOrder` stream recorded into `liquidations_binance` (note: Binance moved
  futures market streams to `/market/ws/`; the old `/ws/` path connects but stays silent)
- tests/test_binance.py

## v2.19.0 (2026-09-28) footprint: contested spikes and forced moves
- `btcgate_contested`: `btcgate_fp_contested` = 1 on the first fast volume switch-on in 24 h whose 15 minute taker
  imbalance is within +/-0.076 (the most balanced third, cut set on 2021-23 only); `btcgate_fp_d15` raw imbalance on
  every candle. balanced spikes: big 4 h move rate x1.20 / 1.22 / 1.32 (2021-23 / 2024-25 / 2026) and x1.28 on 141
  coins never used in the research; after controlling for volume, range and recent volatility the effect held
  (partial IC -0.118, p .005 on the unseen coins)
- `btcgate_forced`: -1 / +1 when the last 15 minutes moved >= 3 sigma, taker flow pushed it (|imbalance| >= 0.15,
  same sign) and the 15 minute open interest change is in the bottom 5 % of 30 days (positions forced out), one per
  60 minutes. such moves retraced +13.3 bp over 60 minutes vs +4.5 bp for the same move with open interest rising
  (diff +8.8 bp, CI +1.8..+16.6, 2023-26; +19.2 bp 2021-22; +5.3 bp 2026 holdout; 4 h +15..+27 bp). the shipped
  function reproduces 96.7 % of the research events and the same returns
- taker volume from Binance usd-m 5m candles (`btcgate_taker_sync` live, `btcgate_taker_history` from data.vision for
  backtests) into table `taker`; the monitor fetches the just-closed bar for every pair at each 5 minute step
- `btcgate_oi_sync(..., five_min_days)`: keeps 30 days of 5m open interest when forced is on (was 1 day)
- settings section `footprint`; tests/test_footprint.py (rules, refractory, no lookahead)

## v2.18.0 (2026-09-28) liquidation recorder
- `BTCGateLiqRecorder`: records Bybit's public `allLiquidation` websocket for the whitelist into table
  `liquidations` (ts, symbol, side, size, price), one background thread, reconnects, resubscribes when the whitelist
  changes. the stream has no history, so this starts the dataset for forced-flow tests (an OI-based forced-flow proxy
  passed its first test in the lab: moves made while OI drains revert more, +8.8 bp over 60 minutes). setting
  `liquidations.record` (true), bybit live / dry run only
- tests/test_liquidations.py (`--live` records 60 seconds)

## v2.17.0 (2026-09-28) DVOL jump
- `btcgate_dvol_*`: Deribit's BTC DVOL (options implied volatility), hourly from the public API. `btcgate_dvol_jump` = 1
  when DVOL is up 5 % or more over the last 6 closed hours: big 4 hour moves 2.29 / 2.22 / 3.82 times as likely beyond
  the turbulence flags (2021-23 / 2024-25 / 2026, p .001 each). the shipped flag matches the research on every hour
  (1476 of 1476 on 48,326 hours) and only uses closed hours. stored in table `dvol`, synced every 5 minutes, a warning
  is logged when the jump switches on. settings section `dvol`
- tests/test_dvol.py

## v2.16.0 (2026-09-28) hack locks, US open and token unlock flags
- announcement locks: `btcgate_lock_kind` 4 = hack on a small chain. DeFiLlama's public hack list (polled every 15
  minutes): a hack on exactly one chain with 50 or fewer recorded hacks locks that chain's native token from the next UTC
  day for 7 days. on 94 unseen coins the token fell 11.1 % vs BTC over those 7 days against 1.6 % (p .003); the shipped
  events match the research set exactly (147 of 147). setting `announcements.hacks` (true)
- `btcgate_us_open_flag`: weekdays 13:00-16:00 UTC, big 4 hour moves 1.23 / 1.62 / 1.31 times as likely (2021-23 /
  2024-25 / 2026). setting `calendar.us_open` (true)
- `btcgate_unlock_*`: big cliff unlocks (>= 5 % of the unlocked supply) from DeFiLlama's emission schedules, flag from
  7 days before to the day after: -5.2 % vs -1.5 % vs BTC on 2026 and unseen coins (the 5 % cut-off was chosen after
  the holdout, so weaker evidence). the shipped events match the research set exactly (1144 of 1144). cached in table
  `unlocks`, refreshed daily in the background. settings `calendar.unlocks` (true), `calendar.unlock_min` (0.05)
- tests/test_calendar.py; tests/test_announcements.py checks the hack lock window

## v2.15.0 (2026-09-28) absorb warning
- `btcgate_fast_dir` also returns `btcgate_f_warn` / `btcgate_f_warn_why` = `absorb`: first fast volume switch-on in
  24 h while BTC is below its 50 day mean, price no higher than +0.5 % over the spike's 15 minutes and the coin in the
  bottom 18 % of its 30 day range. 10 % down before 10 % up: 53.8 / 49.5 / 66.1 % vs 47.9 / 45.8 / 41.9 % without a
  spike (2021-23 / 2024-25 / 2026, 81 Binance coins, p .005 each), but the 3 day return was up in 2024-25, so it
  ships as an experimental warning, not a -1 direction. the shipped version: 51.5 / 49.0 / 66.3 % on ~18 % fewer calls
  (the 1h context needs full windows)
- monitor: logs `warn_absorb` to fast_events and the ledger tag `fwarn_absorb` (scored as down first, never a test
  trade). the direction step now also runs for BTC (catchup still never fires for BTC itself)
- tests/test_dir.py: warnings only on switch-ons, never together with a catchup call, and causal

## v2.14.1 (2026-09-28) strategy guide examples
- docs/strategy_guide.md: a complete example strategy per module (settings, daily turbulence, rolling turbulence, fast
  volume, fast OI, fast direction, FOMC, announcement locks) and a combined stake rule, plus a table of what each
  module is for and not for. every example was backtested through Freqtrade (Binance futures, Oct-Nov 2024)

## v2.14.0 (2026-09-28) catchup_base
- `btcgate_f_dir_why` = `catchup_base` when a catchup call follows a fast volume spike at the bottom of the coin's 30
  day range (pos30 < 0.05) within the previous 7 days. 222 Binance coins: 72.2 % right on 23 calls (2021-23) and 70.8 %
  on 72 calls (2024-26), against 63.7 % and 58.4 % for plain catchup. Adopted as experimental below the planned 100
  calls, the live ledger scores it on its own (tag `fdir_catchup_base`)
- tests/test_dir.py checks the why values and that every catchup_base call has its base spike

## v2.13.2 (2026-09-28) strategy guide
- docs/strategy_guide.md: the functions, what each needs and returns, and a short example strategy (checked through
  freqtrade: the same direction calls as the monitor). the readme links to it
- fix: `btcgate_fast_dir` no longer calls BTC against itself (its 30 day lag vs BTC is exactly 0). the monitor already
  skipped BTC, so live bots are unchanged

## v2.13.1 (2026-09-28) readme
- "what it doesn't do yet" no longer says direction can't be predicted at all: the up lean on volume spikes is the one
  call that holds up, there is no down call yet

## v2.13.0 (2026-09-28) fast direction lean
- `btcgate_f_dir` (+1 / -1 / 0) and `btcgate_f_dir_why`: a direction lean on a fast volume switch-on. First rule,
  `catchup`: BTC above its 50 day mean, coin in the top 44 % of its 30 day range, coin lagging BTC over 30 days. Up
  first (+10 % before -10 % within 7 days) 63.9 % of the time in 2021-23 and 58.6 % in 2024-26 on Binance, 56.5 % on
  Bybit prices (2024-12 .. 2026-08), against about 50 % for the same setup without a spike. Found after several looks,
  so it is being forward tested before anyone trades on it. No down rule yet
- the slower context comes from closed 1 hour candles, so it fits the monitor's startup window
- monitor: setting `fast.dir`, calls logged to `fast_events`, and to the test ledger as tag `fdir_catchup`
- tests/test_dir.py

## v2.12.1 (2026-09-28) readme
- readme rewritten in plain language, same content
- "how fast a move gets picked up": fast volume and fast OI columns on the 14 named moves (a fast layer switched on
  before the price impulse on 10 of 14, fast OI the only signal on the KAS run), data in results/fast_detection_cases.csv

## v2.12.0 (2026-09-28) fast OI layer
- fast OI (`btcgate.fast.btcgate_fast_oi`): 1h open interest change z vs the previous 30 days of on-the-hour changes,
  every 5m candle, latest snapshot at or before the candle's open. `btcgate_f_oi_z` signed (+ leverage building, -
  flushing), `btcgate_f_oi` = build-up z >= 3. re-validated as shipped on 20 coins 2021-12..2026-09: next-4h big move
  lift beyond both volume flags 2.06 / 2.27 / 2.43 (fit / holdout / 2026), p .02 each, on before fast volume in 32-36 %
  of its switch-ons, median 185-212 min earlier. flush side 1.73 / 2.03 / 1.32 (2026 p .059): z only, no flag
- open interest data (`btcgate.oi`): bybit + binance public apis live, binance data.vision archive for history (its
  stamps are 5 min before the api's, shifted: 576/576 exact), store in table `oi`, sync = 30 days of 1h + a day of 5m
- monitor: `fast.oi` / `oi_z` / `oi_days`, background OI sync every 5 min, backtests fill OI history for the timerange,
  `fast` table gets `oi_z` / `oi`, switch-ons in `fast_events` (layer `oi`)
- fix: the `fast` table's 15m max could be wiped by a candle with no z (sqlite max with NULL)
- tests/test_oi.py: causal, the live store (1h + a day of 5m) scores exactly like full 5m history, sliding start

## v2.11.0 (2026-09-28) settings in btcgate.json
- settings in their own file: `user_data/btcgate.json` loaded with freqtrade's `add_config_files`, one section per
  module (trend, turbulence, flow, fast, announcements, calendar, efficacy, hl_archive, probes, ledger). defaults in
  `btcgate/settings.py` (`btcgate_settings`), unknown keys logged, `"module": false` switches a module off. old flat
  keys still read (same behaviour, checked frame for frame). coinalyze key in a private file or `COINALYZE_API_KEY`
- examples/btcgate.json, config_example.json loads it; the example strategy's announcement defaults moved to settings.py
- tests/test_settings.py

## v2.10.2 (2026-09-28) fast volume re-validated at 25 days
- the fast volume test re-run on the shipped function at its shipped 25 day baseline (was measured at 30 days):
  lift beyond the 24h flag 2.73 / 4.10 / 5.71 (fit 2021-23 / holdout 2024-25 / 2026), shifted null ~1.0, p .02 each,
  on before the 24h flag in 94 / 93 / 87 % of its switch-ons, median 13.3 / 12.8 / 10.6 h earlier. 30 day control through
  the same function: 2.79 / 4.05 / 5.80. readme numbers updated
## v2.10.1 (2026-09-28) readme
- readme: fast volume in at a glance + what it measures, footprint result (no reliable edge yet), monitor warm-up
  2450 candles, tests list
- config_example.json lists the `fomc`, `announcements` and `fast` switches

## v2.10.0 (2026-09-28) readable names, research out of the repo
- readable names across the package, monitor and examples (outputs unchanged: golden outputs of the public api,
  monitor frames and example results are identical before / after)
- renamed arguments (positional calls unaffected): `btcgate_efficiency_ratio(n)` -> `window`,
  `btcgate_rolling_pct_rank(x)` / `btcgate_hysteresis_labels(x)` -> `series`, `dn_enter` / `dn_exit` -> `down_enter` /
  `down_exit`, `tcfg` / `fcfg` -> `cfg`, `dcfg` -> `div_cfg`, efficacy `P` -> `panel`, `x` -> `metric`, `st` ->
  `status_table`, `btcgate_persistence(ks)` -> `lags`, `btcgate_forward_stats(fwd)` -> `forward`,
  `btcgate_ann_fetch_binance(cat)` -> `catalog`, `btcgate_fast_volume(df5, df15)` -> `candles_5m`, `candles_15m`,
  `btcgate_bocpd_vol(r)` -> `returns`, `btcgate_hmm_filter(p)` -> `params`. `EfficacyConfig.h` -> `cusum_alarm`
- `btcgate_turbulence_levels`: the 0/1/2 rule shared by daily and rolling turbulence (was written out twice)
- examples/run_demo.py runs again (`DEFAULT_ERAS` import)
- research scripts moved out of the repo; `research/ledger_report.py` -> `tools/ledger_report.py`

## v2.9.0 (2026-09-28) fast volume layer
- fast volume layer (`btcgate.fast`): last-15m volume (3 x 5m) z vs 25 days of 15m candles, `btcgate_f_vol` at z >= 3.
  next-4h big move lift beyond the 24h layer 2.8 / 3.8 / 5.7 (fit / holdout / 2026), on before the 24h flag in 90-96 %
  of cases, median 11-13 h earlier. tested at 30 days, 25 fits binance's startup limit (92-96 % the same flags)
- monitor: switch `fast`, 15m informative candles, tables `fast` + `fast_events`, startup 1600 -> 2450 candles
- tests/test_fast.py: matches the tested 5m version, causal, sliding window == full run

## v2.8.0 (2026-09-28) announcement locks + fomc flag
- announcement locks (`btcgate.announcements`): binance delistings + monitoring tags and upbit warnings, polled every
  minute. `btcgate_lock` / `btcgate_lock_kind` per candle, on from the candle closing 60 s after release. evidence
  (pre-registered, fit 2022-23 / holdout 2024-25 / 2026 held out): binance delist hour -13 to -18 % vs btc, then +24h
  -5.2 / -8.5 / -5.1 % vs ~-0.5 % on random hours (p < .001 every period), 64-78 % of the first day's move is in the
  release hour. monitoring tag +24h -6.9 % (2024-25), -2.3 % (2026, p .005), 76 % of tagged coins delisted later
  (median 57 days). upbit warning -5.3 / -2.7 / -2.0 % (small sample). bybit delistings no effect, not used
- monitor: background poll (upbit every 5th poll, it rate limits), table `announcements` keeps every raw article, logs
  a warning when a whitelisted pair gets locked. switch `announcements`
- example strategy: `announcements` switches `block_longs` (on), `block_shorts`, `exit_longs`, `exit_shorts` (off)
- tests/test_announcements.py: parser on real titles, lock timing + priority, causality, `--live`
- fomc flag (`btcgate.calendar`): `btcgate_fomc` = 1 for 24h after each scheduled fed statement, `btcgate_fomc_hours` =
  hours to the next. fomc 24h moves were 1.3x (2020-23), 2.4x (2024), 1.6x (2025) normal on 83-100 % of 97 coins, and
  turbulence did not flag those days more often. cpi releases showed no effect so they're left out. monitor switch `fomc`
- example strategy rewritten for 5m on the current api (coin + btc labels, stake halved on HIGH turbulence)
- example config added
- readme: exchanges, spot status, kaspa spot vs perp, move detection case studies

## v2.7.0 (2026-09-27) test signal ledger + dry test trades
- monitor forward tests btcgate on plain trades, switch `test_signals` (off by default)
- 3 entries that know nothing about btcgate: `core64` long (4h ema12 > ema200, 5m rsi14 < 45, ema200 < close < ema12),
  `breakdown` short (1h close under the last 20h low), `random` control (~1 per pair per day)
- every signal saved to table `signals` with btcgate state at entry (coin + btc), scored as a virtual trade:
  +/-2 atr (14, 1h), 24h limit, 5m candles
- `test_trades` also opens a real dry trade when the pair is free (`t_core64`, `t_breakdown`, `t_random`, exits `t_tp`,
  stop, `t_24h`)
- `research/ledger_report.py` scores the 4 pre-registered rules vs the random control
- fix: `use_exit_signal = True`, freqtrade only calls `custom_exit` when it's on so the 7 day probe exit never fired
- own repo, cleaner layout (`strategies/`, one `results/`, `docs/`), ruff style
- research: footprint builder + pre-registered footprint test

## v2.6.0 (2026-09-27) efficacy monitor
- `btcgate.efficacy` scores each component on matured outcomes only
- turbulence by lift (hit rate of a +/-15 % move in 7 days), direction by signed rank ic vs the 7 day return
- weekly status WORKING / DECAYING / DEAD / REVIVING: 26 week mean + t-stat, hysteresis (in at t >= 2, out at t < 1,
  dead at mean <= 0, revive at t >= 1.5), 8 week minimum dwell
- daily cusum kept as an early warning only, it flip flops on weak signals
- replay 2021-26, 246 coins: turbulence WORKING all the way (lift +0.37 vs +0.11 reference), crowd 3 changes, direction
  score 5, taker 9
- direction still weakly alive on ic in 2025-26 (~0.03) but faded on the big move yardstick, fee aware test pending
- monitor runs it once a day (switch `efficacy`), weekly history in table `efficacy`

## v2.5.0 (2026-09-26) hyperliquid archive
- hl public api only has current oi / funding / premium, no history, so one snapshot of every perp is saved each hour
  (table `hl_ctx`, ~234 rows an hour)
- `btcgate_hl_archive(db)` / `btcgate_hl_load(db, coin)`, monitor switch `hl_archive` (on, live / dry only)
- builds the history to test if hl has the direction info that faded from cex data in 2025-26

## v2.4.4 (2026-09-26) coinalyze pacing
- coinalyze bills every symbol as a call (40/min), not every request. all venues + oi was ~4,850 calls a day for 150
  coins (2h+ and constant 429s)
- now 5 biggest perp venues (binance, bybit, okx, bitget, hyperliquid), linear usdt/usdc, paced to 38 a minute, oi off
  unless `flow_oi` (~1,310 calls, ~35 min a day)
- caches refresh as each piece of external data lands

## v2.4.3 (2026-09-26) funding pages backwards
- bybit returns nothing if the start is before listing (15/150 pairs), feeder now pages back from now to 200 days or
  listing

## v2.4.2 (2026-09-26) full funding history live
- live funding candles stop at ~200 settlements (bybit ~17 days) and local files go stale, so funding z was missing live
- feeder downloads 200 days of funding per pair via ccxt (matches local files)
- rolling layer counts no settlement as 0 only within 8h of a known one, longer gaps stay missing
- daily snapshot logs the last closed day (was a day behind)

## v2.4.1 (2026-09-26) funding in both columns
- some bybit files have the rate in `open` and `funding_rate` on different rows, now merged (monitor crashed on
  AAVE / SAND / XRP)

## v2.4 (2026-09-26) rolling 24h turbulence
- `btcgate_compute_turbulence_rolling(h1_df, funding)`, same thresholds as daily on a rolling 24h window every closed
  hour. baselines end 24h back (30d volume, 60d funding), needs ~123 days of funding
- 170 coins binance + bybit 1h (`results/rolling24_turbulence.csv`):

| HIGH | rolling 24h | daily close |
|---|---|---|
| up +15 % / 7d lift | 1.48 | 1.44 |
| down -15 % / 7d lift | 1.38 | 1.37 |
| coins with lift > 1 | 158/170 | 154/170 |

- holds per exchange and in 2019-23 and 2024-26
- matches the daily label at the day close 98.2 % of the time, flags daily HIGH onsets earlier 98 % of the time (median
  12h, p25 7h, p75 18h)
- causal 45/45, live (1600 1h bars) == backtest
- monitor: replaces the volume only hourly layer (`btcgate_r_*`, table `rolling`), startup 800 -> 1600

## v2.3 (2026-09-26) cross exchange flow via coinalyze
- `btcgate_fetch_coinalyze` sums daily flow over every usdt/usd/usdc perp coinalyze covers
- liqs -> `liq_long`, `liq_short`. taker -> `taker_share`. crowd -> `gls` (binance + bybit only). oi stored, not scored
- monitor `flow_source`: `coinalyze` (default) or `binance`
- coinalyze binance taker share = data.vision (corr 0.99-1.00). all venue taker and crowd differ from binance
  (corr 0.44-0.86). the +7.7pp direction result was on binance inputs, coinalyze source not re-validated
- no delisted coins on coinalyze, data.vision stays the research data

## v2.2 (2026-09-26) btcgate_ naming
- every function and output column starts with `btcgate_`, no clashes with strategy indicators
- `btcgate.compat` keeps the old names and `regime_*` columns so older scripts still run
- results identical to v2.1

## v2.1 (2026-09-26) switchboard + experimental direction

```python
from btcgate import BTCGateConfig, compute_all
cfg = BTCGateConfig(turbulence=True, flow_liquidations=True, flow_crowd=True, flow_taker=True)
out = compute_all(df, cfg, market=btc_daily)
```

| switch | module | status | needs |
|---|---|---|---|
| `trend` (on) | trend / chop / vol / risk labels | label only | close |
| `turbulence` (on) | big move risk | validated | volume (+ funding_8h) |
| `divergence` | coin vs market | label only | close + `market=` |
| `flow_liquidations` | liq imbalance + short liq spike | experimental | liq_long, liq_short |
| `flow_crowd` | global long/short accounts (contrarian) | experimental | gls |
| `flow_taker` | taker buy share | experimental | taker_buy_volume |

- combined: risk level (= turbulence), direction score -1..1 (mean of the direction parts that have data), direction
  -1 / 0 / 1 (neutral band 0.25). a module that's off or has no data drops out
- causal 120/120, live == backtest at 800 bars

Direction, next 7 days, spread = [P(+15 %) - P(-15 %)] label up minus label down:

| parts | coins | all days | coins agreeing | 2020-21 / 22-23 / 24 / 25-26 | HIGH turb days | HIGH by era |
|---|---|---|---|---|---|---|
| crowd + taker (incl. 146 delisted) | 245 | +6.0pp | 169/242 | +3.0 / +10.2 / +10.7 / +0.6 | +3.9 | -0.5 / +16.7 / +17.5 / -6.1 |
| liqs + crowd + taker | 111 | +7.7pp | 93/111 | +2.1 / +10.3 / +12.9 / +1.7 | +10.8 | -3.1 / +25.8 / +26.6 / +7.6 |

- single parts: short liq spike +6.8pp (91/111), liq imbalance +4.8pp, crowd long -5.7pp (contrarian)
- every single part fades in 2025-26. experimental, watch it, don't size or gate on it yet

## v2.0 (2026-09-26) turbulence axis
- big move risk from each coin's own relative volume and funding, no pair list, scored after 60 days (like AgeFilter)

| column | meaning |
|---|---|
| `regime_vol_z` | log volume z vs own last 30 bars |
| `regime_fund_z` | funding (% per 8h) robust z vs own 60 bar median / mad |
| `regime_turb` | 0 normal / 1 elevated (vol_z >= 1 or fund_z >= 2) / 2 high (vol_z >= 2 or fund_z >= 3) / -9 warm-up |

1d bars, lift = rate of a +15 % move within 7 days vs that set's base:

| set | coins | HIGH up lift | HIGH down lift | coins agreeing | ELEVATED up lift |
|---|---|---|---|---|---|
| binance majors 2020-26 | 72 | 1.53 | 1.42 | 70/72 | 1.23 |
| binance held out | 28 | 1.46 | 1.27 | 25/28 | 1.14 |
| bybit new coins | 20 | 1.50 | 1.32 | 15/20 | 1.23 |

- causal 75/75, live == backtest at 800 bars
- history needed: < 45 days unreliable, 60+ reliable (1.35), 180+ strongest (1.55)
- big move either way, use it for sizing, stop width and staying out of chaos, not direction
- absolute funding levels don't transfer (new coins run about half the majors' funding), so everything is relative
- label only: trend (ema200 z-hysteresis) separated 0/14 alts vs random labels. divergence didn't explain squeezes
  (p 0.085). volatility forecasts next 24h vol 15/15 at 1h, which is where turbulence came from
- still open then: direction, new listings, intraday turbulence
