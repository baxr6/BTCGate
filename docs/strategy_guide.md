# Using BTCGate in your own strategy

Every label is a plain function that takes candles and returns columns, so you can call them from any strategy's
`populate_indicators`. All of them only use closed candles, so a backtest sees the same values as the live bot.

| function | give it | you get |
|---|---|---|
| `btcgate_compute_all(daily, cfg)` | daily OHLCV, optionally `funding_8h` | `btcgate_turb`, `btcgate_trend`, `btcgate_risk`, `btcgate_direction_score` and the scores behind them |
| `btcgate_compute_turbulence_rolling(hourly, funding)` | 1h `close` and `volume`, funding candles | `btcgate_r_turb`, `btcgate_r_vol_z`, `btcgate_r_fund_z` |
| `btcgate_fast_volume(candles_5m, candles_15m)` | 5m and 15m candles | `btcgate_f_vol` (0/1), `btcgate_f_vol_z` |
| `btcgate_fast_oi(candles_5m, oi)` | 5m candles, open interest snapshots (`btcgate_oi_sync` keeps them in a small SQLite file, `btcgate_oi_load` reads them back) | `btcgate_f_oi` (0/1), `btcgate_f_oi_z` |
| `btcgate_oi_change(candles_5m, oi)` | same inputs as fast OI (30 days of snapshots) | `btcgate_oi_pct` (0 = biggest 5m OI drop of the last 30 days, 1 = biggest rise), `btcgate_oi_ext` (0..1, either tail) |
| `btcgate_risk_features(candles_15m)` + `btcgate_risk_prob(features, fast_vol_z, dvol_6h, us_open)` | 31 days of 15m candles, the fast volume z, DVOL 6h change, US-open flag | `btcgate_risk_prob`: chance of a 4 h move >= 3x the coin's usual one (base rate ~11 %) |
| `btcgate_fast_dir(candles_5m, vol_flag, coin_1h, btc_1h)` | 5m candles, the `btcgate_f_vol` column, the coin's and BTC's 1h candles | `btcgate_f_dir` (+1 / 0), `btcgate_f_dir_why`, `btcgate_f_warn` (1 / 0), `btcgate_f_warn_why` |
| `btcgate_fomc_flag(dates)` | the candle dates | `btcgate_fomc`, `btcgate_fomc_hours` |
| `btcgate_us_open_flag(dates)` | the candle dates | `btcgate_us_open` |
| `btcgate_contested(candles_5m, vol_flag, taker)` | 5m candles, the `btcgate_f_vol` column, taker bars from `btcgate_taker_load(db, pair)` after `btcgate_taker_sync(db, pair)` (live) or `btcgate_taker_history(db, pair, start, end)` (backtest) | `btcgate_fp_d15`, `btcgate_fp_contested` |
| `btcgate_forced(candles_5m, candles_15m, taker, oi)` | 5m and 15m candles, taker bars, 5m open interest from `btcgate_oi_load(db, pair)` (30 days) | `btcgate_forced`, `btcgate_forced_z`, `btcgate_forced_poi` |
| `BTCGateLiqRecorder(db).set_symbols(symbols)` | a SQLite path, Bybit symbols (`btcgate_liq_symbol(pair)`) | records liquidations in the background; read them with `btcgate_liq_load(db, symbol, since)` |
| `btcgate_dvol_flag(dates, dvol)` | candle dates, hourly DVOL from `btcgate_dvol_load(db)` after `btcgate_dvol_sync(db)` | `btcgate_dvol_6h`, `btcgate_dvol_jump` |
| `btcgate_unlock_flag(dates, coin, events)` | candle dates, the coin, events from `btcgate_unlock_load(db)` after `btcgate_unlock_sync(db)` | `btcgate_unlock`, `btcgate_unlock_days` |
| `btcgate_ann_flag(dates, coin, events)` | candle dates, the coin, events from `btcgate_ann_parse(btcgate_ann_load(db))` after `btcgate_ann_sync(db)` | `btcgate_lock`, `btcgate_lock_kind` |

Each function returns a frame with the same index as the candles you pass, so assign columns with `.to_numpy()`.

## Examples, one per module

Each example below is a complete 5 minute futures strategy you can copy and run. The entry is a deliberately simple
placeholder (close above its 20 candle average) so the BTCGate part stands out; swap in your own. Every example was run
through a Freqtrade backtest before it went in here.

What each module is for, in one line:

| module | use it for | don't use it for |
|---|---|---|
| daily turbulence / trend | sizing down or pausing in dangerous conditions | picking direction |
| rolling 24 h turbulence | the same, but it reacts within hours | picking direction |
| fast volume | tightening protection when a big move is starting | picking direction |
| fast OI | an early warning that leverage is piling in | picking direction |
| fast direction | leaning long / not shorting after a catch-up spike | entries on its own |
| absorb warning | information only (failed its review) | blocking longs or shorting: both did worse than random |
| FOMC | avoiding the 24 hours after a Fed statement | anything else |
| contested spike | expecting a real move: wider stops or smaller size after a balanced spike | direction |
| forced move | not shorting into a forced dump (-1) or chasing a forced squeeze (+1) for the next hour | a standalone fade (close to costs) |
| DVOL jump | sizing down or tightening stops market wide when option traders pay up for protection | direction |
| US open | sizing down or pausing new entries on weekdays 13:00-16:00 UTC | direction |
| token unlocks | staying out of longs in the week before a big unlock | shorting on its own (the move is modest) |
| announcement locks | staying out of coins being delisted, tagged or hacked | shorts (the drop has usually happened) |

### Settings

Read the `btcgate` settings once in `bot_start`. Every default is filled in, so a missing key never breaks anything.

```python
import logging

from freqtrade.strategy import IStrategy

from btcgate import btcgate_settings

logger = logging.getLogger(__name__)


class SettingsExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10

    def bot_start(self, **kwargs):
        self.bg, unknown = btcgate_settings(self.config.get("btcgate"))
        if unknown:
            logger.warning(f"unknown btcgate settings: {unknown}")

    def populate_indicators(self, dataframe, metadata):
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        dataframe["enter_long"] = (dataframe["close"] > dataframe["close"].rolling(20).mean()).astype(int)
        if self.bg["calendar"]["fomc"]:  # each section / key from btcgate.json, defaults filled in
            dataframe["fomc_on"] = 1
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe
```

### Daily turbulence and trend: size down on HIGH days

The daily labels are the core of BTCGate. Turbulence says how big moves are likely to be, not which way, so the
natural use is a smaller stake while the coin is HIGH.

```python
import pandas as pd
from freqtrade.enums import CandleType
from freqtrade.strategy import IStrategy, merge_informative_pair

from btcgate import BTCGateConfig, btcgate_compute_all, btcgate_funding_per_8h


class TurbulenceExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10
    startup_candle_count = 1600  # the daily trend needs about 600 days of daily candles

    def informative_pairs(self):
        pairs = self.dp.current_whitelist()
        return [(p, "1d") for p in pairs] + [(p, "1h", CandleType.FUNDING_RATE) for p in pairs]

    def populate_indicators(self, dataframe, metadata):
        pair = metadata["pair"]
        daily = self.dp.get_pair_dataframe(pair, "1d").set_index("date")
        daily = daily[["open", "high", "low", "close", "volume"]].astype(float)
        funding = self.dp.get_pair_dataframe(pair, "1h", candle_type=CandleType.FUNDING_RATE)
        if funding is not None and not funding.empty:
            daily["funding_8h"] = btcgate_funding_per_8h(funding, daily.index, 24.0)
        labels = btcgate_compute_all(daily, BTCGateConfig())[["btcgate_turb", "btcgate_trend"]].reset_index()
        dataframe = merge_informative_pair(dataframe, labels, self.timeframe, "1d", ffill=True)
        return dataframe.rename(columns={"btcgate_turb_1d": "btcgate_turb", "btcgate_trend_1d": "btcgate_trend"})

    def populate_entry_trend(self, dataframe, metadata):
        dataframe["enter_long"] = (dataframe["close"] > dataframe["close"].rolling(20).mean()).astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe

    def custom_stake_amount(self, pair, current_time, current_rate, proposed_stake, min_stake, max_stake,
                            leverage, entry_tag, side, **kwargs):
        df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
        if df is not None and not df.empty and df.iloc[-1].get("btcgate_turb") == 2:
            return max(proposed_stake * 0.5, min_stake or 0.0)  # half size on HIGH turbulence days
        return proposed_stake
```

### Rolling 24 hour turbulence: pause new entries while HIGH

The same idea, recalculated every closed hour on a rolling 24 hour window, so it reacts within hours instead of at the
next daily close.

```python
from freqtrade.enums import CandleType
from freqtrade.strategy import IStrategy, merge_informative_pair

from btcgate import btcgate_compute_turbulence_rolling


class RollingTurbulenceExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10
    startup_candle_count = 1600  # 60 days of 1h candles for the baseline

    def informative_pairs(self):
        pairs = self.dp.current_whitelist()
        return [(p, "1h") for p in pairs] + [(p, "1h", CandleType.FUNDING_RATE) for p in pairs]

    def populate_indicators(self, dataframe, metadata):
        pair = metadata["pair"]
        hourly = self.dp.get_pair_dataframe(pair, "1h").set_index("date")[["close", "volume"]].astype(float)
        funding = self.dp.get_pair_dataframe(pair, "1h", candle_type=CandleType.FUNDING_RATE)
        rolling = btcgate_compute_turbulence_rolling(hourly, funding)[["btcgate_r_turb"]].reset_index()
        dataframe = merge_informative_pair(dataframe, rolling, self.timeframe, "1h", ffill=True)
        return dataframe.rename(columns={"btcgate_r_turb_1h": "btcgate_r_turb"})

    def populate_entry_trend(self, dataframe, metadata):
        calm = dataframe["btcgate_r_turb"] != 2  # no new entries while the last 24 hours are HIGH
        dataframe["enter_long"] = ((dataframe["close"] > dataframe["close"].rolling(20).mean()) & calm).astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe
```

### Fast volume: tighten the stop when a big move is starting

Fast volume switches on hours before the 24 hour flag when volume spikes. It says a big move is likely, not which way,
so here it tightens the stop on open trades instead of opening or closing anything.

```python
from freqtrade.strategy import IStrategy

from btcgate import btcgate_fast_volume


class FastVolumeExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10
    use_custom_stoploss = True
    startup_candle_count = 2450  # 25 days of 15m candles

    def informative_pairs(self):
        return [(p, "15m") for p in self.dp.current_whitelist()]

    def populate_indicators(self, dataframe, metadata):
        fast = btcgate_fast_volume(dataframe, self.dp.get_pair_dataframe(metadata["pair"], "15m"))
        dataframe["btcgate_f_vol"] = fast["btcgate_f_vol"].to_numpy()
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        dataframe["enter_long"] = (dataframe["close"] > dataframe["close"].rolling(20).mean()).astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe

    def custom_stoploss(self, pair, trade, current_time, current_rate, current_profit, after_fill, **kwargs):
        df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
        if df is not None and not df.empty and df.iloc[-1]["btcgate_f_vol"] == 1:
            return -0.04  # 4 % below the current price while a volume spike is on
        return None  # otherwise keep the normal stoploss
```

### Fast OI: warning when leverage piles in

Fast OI needs open interest snapshots, which Freqtrade doesn't provide, so BTCGate keeps them in a small SQLite file.
Live, sync them in the background every few minutes; in a backtest, fill the range once at the start. Bybit and
Binance are supported (public APIs, no key).

```python
import os
import threading
import time

import pandas as pd
from freqtrade.configuration import TimeRange
from freqtrade.enums import RunMode
from freqtrade.strategy import IStrategy

from btcgate import btcgate_fast_oi, btcgate_oi_history, btcgate_oi_load, btcgate_oi_sync


class FastOIExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10

    def bot_start(self, **kwargs):
        self.oi_db = os.path.join(self.config["user_data_dir"], "btcgate_oi.sqlite")
        self.exchange_name = self.config["exchange"]["name"]
        self._oi_t = 0.0
        if self.dp.runmode in (RunMode.BACKTEST, RunMode.HYPEROPT):  # fill the backtest's timerange (+ 31 day baseline)
            tr = TimeRange.parse_timerange(self.config["timerange"])
            start = pd.Timestamp(tr.startdt) - pd.Timedelta(days=31)
            end = pd.Timestamp(tr.stopdt) if tr.stopdt else pd.Timestamp.now(tz="UTC")
            for pair in self.config["exchange"]["pair_whitelist"]:
                btcgate_oi_history(self.oi_db, self.exchange_name, pair, start, end)

    def bot_loop_start(self, current_time, **kwargs):
        live = self.dp.runmode in (RunMode.LIVE, RunMode.DRY_RUN)
        if not live or time.time() - self._oi_t < 300:
            return
        self._oi_t = time.time()
        pairs = self.dp.current_whitelist()
        threading.Thread(
            target=lambda: [btcgate_oi_sync(self.oi_db, self.exchange_name, p) for p in pairs], daemon=True
        ).start()

    def populate_indicators(self, dataframe, metadata):
        since = dataframe["date"].iloc[0] - pd.Timedelta(days=31)
        oi = btcgate_oi_load(self.oi_db, metadata["pair"], since)
        if len(oi):
            fast_oi = btcgate_fast_oi(dataframe, oi)
            dataframe["btcgate_f_oi"] = fast_oi["btcgate_f_oi"].to_numpy()
        else:
            dataframe["btcgate_f_oi"] = 0
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        calm = dataframe["btcgate_f_oi"] == 0  # hold off while leverage is building fast
        dataframe["enter_long"] = ((dataframe["close"] > dataframe["close"].rolling(20).mean()) & calm).astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe
```

### Risk probability: size by the chance of a big move

`btcgate_risk_prob` is a probability, not a direction. Use it where a big move hurts more than it helps, e.g. leverage on
a short. Tested (not yet as a sizing rule): ranks big 4 h moves better than recent volatility alone (ROC-AUC 0.716 vs
0.705 on majors 2024-26, 0.704 vs 0.695 on 15 unseen alts; Diebold-Mariano t 8.6 / 10.6).

```python
def leverage(self, pair, current_time, current_rate, proposed_leverage, max_leverage, entry_tag, side, **kwargs):
    df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
    p = df["btcgate_risk_prob"].iloc[-1] if "btcgate_risk_prob" in df else float("nan")
    return min(proposed_leverage, 2.0) if p == p and p >= 0.30 else proposed_leverage  # 0.30: an example cut, untested
```

### Open interest change: information only

`btcgate_oi_pct` / `btcgate_oi_ext` show how unusual the last 5 minutes of open interest change is for this coin. Both
tails (big build-ups and big flushes) are followed by bigger moves: about 2x the big-move rate at the 1 % tails before
matching, 1.2-1.4x after matching on volume and volatility. It adds nothing to `btcgate_risk_prob` and says nothing
about direction (footprint direction tests: none).

### Fast direction: don't short after a catch-up spike

`btcgate_f_dir` is +1 on the candle where fast volume switches on and the coin looks like a laggard catching up during
a BTC uptrend. It is a tilt in the odds (about 56-60 % right recently, about 71 % for `catchup_base`), so the natural
use is as a filter: allow longs and block shorts on that candle, or on the next few.

```python
from freqtrade.strategy import IStrategy

from btcgate import btcgate_fast_dir, btcgate_fast_volume

BTC = "BTC/USDT:USDT"


class FastDirExample(IStrategy):
    timeframe = "5m"
    can_short = True
    minimal_roi = {"0": 0.05}
    stoploss = -0.10
    startup_candle_count = 2450

    def informative_pairs(self):
        pairs = self.dp.current_whitelist()
        return [(p, "15m") for p in pairs] + [(p, "1h") for p in pairs] + [(BTC, "1h")]

    def populate_indicators(self, dataframe, metadata):
        pair = metadata["pair"]
        fast = btcgate_fast_volume(dataframe, self.dp.get_pair_dataframe(pair, "15m"))
        dataframe["btcgate_f_vol"] = fast["btcgate_f_vol"].to_numpy()
        lean = btcgate_fast_dir(
            dataframe, dataframe["btcgate_f_vol"],
            self.dp.get_pair_dataframe(pair, "1h"), self.dp.get_pair_dataframe(BTC, "1h"),
        )
        dataframe["btcgate_f_dir"] = lean["btcgate_f_dir"].to_numpy()
        # keep the lean for 12 candles (an hour) after the call
        dataframe["lean_up"] = dataframe["btcgate_f_dir"].rolling(12, min_periods=1).max() == 1
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        ma = dataframe["close"].rolling(20).mean()
        dataframe["enter_long"] = (dataframe["close"] > ma).astype(int)
        dataframe["enter_short"] = ((dataframe["close"] < ma) & ~dataframe["lean_up"]).astype(int)  # no shorts into it
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe
```

### Absorb warning: tighten long stops when a sharp drop is more likely

`btcgate_f_warn` is 1 on the candle where fast volume switches on while BTC is below its 50 day average, the price did
not rise during the spike and the coin is near the bottom of its 30 day range: heavy volume that cannot lift the price.
A drop of 10 % before a rise of 10 % was more likely afterwards, but the price often bounced within 3 days, so it is a
warning for longs, not a short signal. It comes from the same `btcgate_fast_dir` call.

```python
from freqtrade.strategy import IStrategy

from btcgate import btcgate_fast_dir, btcgate_fast_volume

BTC = "BTC/USDT:USDT"


class AbsorbWarningExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10
    use_custom_stoploss = True
    startup_candle_count = 2450

    def informative_pairs(self):
        pairs = self.dp.current_whitelist()
        return [(p, "15m") for p in pairs] + [(p, "1h") for p in pairs] + [(BTC, "1h")]

    def populate_indicators(self, dataframe, metadata):
        pair = metadata["pair"]
        fast = btcgate_fast_volume(dataframe, self.dp.get_pair_dataframe(pair, "15m"))
        dataframe["btcgate_f_vol"] = fast["btcgate_f_vol"].to_numpy()
        out = btcgate_fast_dir(
            dataframe, dataframe["btcgate_f_vol"],
            self.dp.get_pair_dataframe(pair, "1h"), self.dp.get_pair_dataframe(BTC, "1h"),
        )
        dataframe["btcgate_f_warn"] = out["btcgate_f_warn"].to_numpy()
        # keep the warning for a day after it fires
        dataframe["warned"] = dataframe["btcgate_f_warn"].rolling(288, min_periods=1).max() == 1
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        ok = ~dataframe["warned"]  # no new longs during the warning
        dataframe["enter_long"] = ((dataframe["close"] > dataframe["close"].rolling(20).mean()) & ok).astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe

    def custom_stoploss(self, pair, trade, current_time, current_rate, current_profit, after_fill, **kwargs):
        df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
        if df is not None and not df.empty and df.iloc[-1]["warned"]:
            return -0.03  # 3 % below the current price while warned
        return None
```

### FOMC: no new entries in the 24 hours after a Fed statement

Moves in the day after a scheduled Fed statement were 1.3 to 2.4 times normal size. The dates are known in advance,
so there is no lookahead.

```python
from freqtrade.strategy import IStrategy

from btcgate import btcgate_fomc_flag


class FomcExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10

    def populate_indicators(self, dataframe, metadata):
        dataframe["btcgate_fomc"] = btcgate_fomc_flag(dataframe["date"])["btcgate_fomc"].to_numpy()
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        quiet = dataframe["btcgate_fomc"] == 0
        dataframe["enter_long"] = ((dataframe["close"] > dataframe["close"].rolling(20).mean()) & quiet).astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe
```

### DVOL jump: size down when options volatility jumps

`btcgate_dvol_jump` is 1 while BTC's DVOL is up 5 % or more over the last 6 closed hours. It is the same for every
coin, so read it once and use it for sizing.

```python
import os

from freqtrade.strategy import IStrategy

from btcgate import btcgate_dvol_flag, btcgate_dvol_load, btcgate_dvol_sync


class DvolExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10

    def bot_start(self, **kwargs):
        self.dvol_db = os.path.join(self.config["user_data_dir"], "btcgate_dvol.sqlite")
        btcgate_dvol_sync(self.dvol_db)  # about 30 s the first time, then only the new hours
        self.dvol = btcgate_dvol_load(self.dvol_db)

    def populate_indicators(self, dataframe, metadata):
        dataframe["btcgate_dvol_jump"] = btcgate_dvol_flag(dataframe["date"], self.dvol)["btcgate_dvol_jump"].to_numpy()
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        dataframe["enter_long"] = (dataframe["close"] > dataframe["close"].rolling(20).mean()).astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe

    def custom_stake_amount(self, pair, current_time, current_rate, proposed_stake, min_stake, max_stake,
                            leverage, entry_tag, side, **kwargs):
        df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
        if df is not None and not df.empty and df.iloc[-1]["btcgate_dvol_jump"] == 1:
            return max(proposed_stake * 0.5, min_stake or 0.0)  # half size while DVOL is jumping
        return proposed_stake
```

Live, refresh with `btcgate_dvol_sync` from a background thread in `bot_loop_start` every few minutes and reload.

### Calendar: US open and big token unlocks

Both are known in advance. The US open window is fixed; unlock schedules come from DeFiLlama and are cached in a small
SQLite file, refreshed once a day.

```python
import os

from freqtrade.strategy import IStrategy

from btcgate import btcgate_unlock_flag, btcgate_unlock_load, btcgate_unlock_sync, btcgate_us_open_flag


class CalendarExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10

    def bot_start(self, **kwargs):
        self.unlock_db = os.path.join(self.config["user_data_dir"], "btcgate_unlocks.sqlite")
        btcgate_unlock_sync(self.unlock_db)  # a few minutes the first time, then at most once a day
        self.unlocks = btcgate_unlock_load(self.unlock_db)

    def populate_indicators(self, dataframe, metadata):
        dataframe["btcgate_us_open"] = btcgate_us_open_flag(dataframe["date"])["btcgate_us_open"].to_numpy()
        unlock = btcgate_unlock_flag(dataframe["date"], metadata["pair"].split("/")[0], self.unlocks)
        dataframe["btcgate_unlock"] = unlock["btcgate_unlock"].to_numpy()
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        quiet = (dataframe["btcgate_us_open"] == 0) & (dataframe["btcgate_unlock"] == 0)
        dataframe["enter_long"] = ((dataframe["close"] > dataframe["close"].rolling(20).mean()) & quiet).astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe
```

In a live bot, call `btcgate_unlock_sync` from a background thread in `bot_loop_start` once an hour (it only downloads
when the cache is a day old), the way the announcement example does.

### Announcement locks: stay out of delisted or tagged coins

Binance delistings, Binance monitoring tags and Upbit warnings lock a coin from the first candle that closes at least
60 seconds after the release. A hack on a small chain (from DeFiLlama, daily dates) locks that chain's token from the
next UTC day for 7 days. Sync the announcements in the background while live; in a backtest, sync the history once.

```python
import os
import threading
import time

from freqtrade.enums import RunMode
from freqtrade.strategy import IStrategy

from btcgate import btcgate_ann_flag, btcgate_ann_load, btcgate_ann_parse, btcgate_ann_sync


class AnnouncementExample(IStrategy):
    timeframe = "5m"
    minimal_roi = {"0": 0.05}
    stoploss = -0.10

    def bot_start(self, **kwargs):
        self.ann_db = os.path.join(self.config["user_data_dir"], "btcgate_announcements.sqlite")
        if self.dp.runmode in (RunMode.BACKTEST, RunMode.HYPEROPT):
            btcgate_ann_sync(self.ann_db)  # the first sync pulls the history back to 2022
        self.events = btcgate_ann_parse(btcgate_ann_load(self.ann_db))
        self._ann_t = 0.0

    def bot_loop_start(self, current_time, **kwargs):
        live = self.dp.runmode in (RunMode.LIVE, RunMode.DRY_RUN)
        if not live or time.time() - self._ann_t < 60:
            return
        self._ann_t = time.time()

        def sync():
            if btcgate_ann_sync(self.ann_db):
                self.events = btcgate_ann_parse(btcgate_ann_load(self.ann_db))

        threading.Thread(target=sync, daemon=True).start()

    def populate_indicators(self, dataframe, metadata):
        coin = metadata["pair"].split("/")[0]
        dataframe["btcgate_lock"] = btcgate_ann_flag(dataframe["date"], coin, self.events)["btcgate_lock"].to_numpy()
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        unlocked = dataframe["btcgate_lock"] == 0
        dataframe["enter_long"] = ((dataframe["close"] > dataframe["close"].rolling(20).mean()) & unlocked).astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        return dataframe
```

### Putting it together: one stake rule

The layers stack naturally in `custom_stake_amount`. This builds on the examples above: it expects `btcgate_turb`,
`btcgate_fomc` and `btcgate_f_vol` to be in the dataframe.

```python
    def custom_stake_amount(self, pair, current_time, current_rate, proposed_stake, min_stake, max_stake,
                            leverage, entry_tag, side, **kwargs):
        df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
        if df is None or df.empty:
            return proposed_stake
        last = df.iloc[-1]
        size = 1.0
        if last.get("btcgate_turb") == 2:
            size *= 0.5  # HIGH turbulence day
        if last.get("btcgate_fomc") == 1:
            size *= 0.5  # within 24 hours of a Fed statement
        if last.get("btcgate_f_vol") == 1:
            size *= 0.75  # a volume spike is on right now
        return max(proposed_stake * size, min_stake or 0.0)
```

`examples/freqtrade_btcgate_example.py` is a full strategy that wires in the daily labels, the FOMC flag and the
announcement lock this way.

## Notes

- The fast layers need a 5m base timeframe and a warm-up of 2450 candles per timeframe (25 days of 15m candles for fast
  volume). Binance allows up to 2494.
- `btcgate_fast_dir` only calls on the candle where fast volume switches on (at most once per coin per 24 hours) and
  never for BTC itself. `btcgate_f_dir_why` says which rule fired: `catchup_base` means the coin also had a fast volume
  spike at the very bottom of its 30 day range in the previous 7 days. It was right about 71 % of the time on 72 calls
  in 2024-26 against about 58 % for plain `catchup`, and is marked experimental because the sample is small.
- `btcgate_f_warn` / `btcgate_f_warn_why` (`absorb`) come from the same call and can fire for BTC too. Failed its
  review (6 November 2026): it fires on days the whole market falls, so against other coins on the same day it is no
  better than random. Blocking dip-buy longs on it removed the big rebound winners, and shorting on it lost to random
  shorts at every stop (5-20 %, none, 2 x ATR) and hold (24 h-7 days) tested on 2021-26. Kept as information only.
- `btcgate_settings(config.get("btcgate"))` returns all of BTCGate's settings with every default filled in, so the
  examples can be switched on and off from `btcgate.json`.
