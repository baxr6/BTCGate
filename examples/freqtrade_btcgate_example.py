"""btcgate labels in a 5m strategy, stake halved on HIGH turbulence or after fomc, announcement locks per side"""

import os
import threading
import time

import numpy as np
import pandas as pd
from pandas import DataFrame

from freqtrade.enums import CandleType, RunMode
from freqtrade.strategy import IStrategy, merge_informative_pair

from btcgate import (
  BTCGateConfig,
  btcgate_ann_flag,
  btcgate_ann_load,
  btcgate_ann_parse,
  btcgate_ann_sync,
  btcgate_compute_all,
  btcgate_compute_turbulence_rolling,
  btcgate_fomc_flag,
  btcgate_funding_per_8h,
  btcgate_settings,
)

DAILY_COLS = ["btcgate_turb", "btcgate_trend", "btcgate_risk"]


class BTCGateExample(IStrategy):
  INTERFACE_VERSION = 3
  timeframe = "5m"
  can_short = True
  process_only_new_candles = True
  # daily trend needs 600 days, rolling turb 60 days of 1h
  startup_candle_count = 1600
  minimal_roi = {"0": 0.05}
  stoploss = -0.10

  def bot_start(self, **kwargs) -> None:
    # exchange announcement locks (binance delist / monitoring tag, upbit warning), synced into our own small db
    # settings: "announcements" section of btcgate.json, defaults in btcgate/settings.py
    self.ann_cfg = btcgate_settings(self.config.get("btcgate"))[0]["announcements"]
    self.ann_db = os.path.join(self.config["user_data_dir"], "btcgate_announcements.sqlite")
    if self.ann_cfg["enabled"] and self.dp.runmode in (RunMode.BACKTEST, RunMode.HYPEROPT):
      btcgate_ann_sync(self.ann_db, self.ann_cfg["upbit"], hacks=self.ann_cfg["hacks"])
    self.ann = btcgate_ann_parse(btcgate_ann_load(self.ann_db)) if self.ann_cfg["enabled"] else None
    self._ann_t, self._ann_busy = 0.0, False

  def bot_loop_start(self, current_time, **kwargs) -> None:
    # poll once a minute in the background, most of a delisting move is in the first hour
    live = self.dp.runmode in (RunMode.LIVE, RunMode.DRY_RUN)
    if not live or self.ann is None or time.time() - self._ann_t < self.ann_cfg["poll_secs"] or self._ann_busy:
      return
    self._ann_t, self._ann_busy = time.time(), True

    def run():
      try:
        if btcgate_ann_sync(self.ann_db, self.ann_cfg["upbit"], hacks=self.ann_cfg["hacks"]):
          self.ann = btcgate_ann_parse(btcgate_ann_load(self.ann_db))
      finally:
        self._ann_busy = False

    threading.Thread(target=run, daemon=True).start()

  def btc_pair(self) -> str:
    stake = self.config["stake_currency"]
    return f"BTC/{stake}:{stake}" if self.futures() else f"BTC/{stake}"

  def futures(self) -> bool:
    return self.config.get("trading_mode") == "futures"

  def informative_pairs(self):
    pairs = self.dp.current_whitelist()
    needed = [(pair, "1d") for pair in pairs] + [(pair, "1h") for pair in pairs] + [(self.btc_pair(), "1d")]
    if self.futures():
      needed += [(pair, "1h", CandleType.FUNDING_RATE) for pair in pairs + [self.btc_pair()]]
    return needed

  def funding(self, pair: str) -> DataFrame | None:
    if not self.futures():
      return None
    funding = self.dp.get_pair_dataframe(pair=pair, timeframe="1h", candle_type=CandleType.FUNDING_RATE)
    return None if funding is None or funding.empty else funding[["date", "open"]].dropna()

  def daily_labels(self, pair: str, prefix: str) -> DataFrame | None:
    candles = self.dp.get_pair_dataframe(pair=pair, timeframe="1d")
    if candles is None or candles.empty:
      return None
    daily = candles.set_index("date")[["open", "high", "low", "close", "volume"]].astype(float)
    funding = self.funding(pair)
    if funding is not None:
      daily["funding_8h"] = btcgate_funding_per_8h(funding, daily.index, 24.0)
    labels = btcgate_compute_all(daily, BTCGateConfig())[DAILY_COLS]
    return labels.rename(columns={col: col.replace("btcgate_", prefix) for col in DAILY_COLS}).reset_index()

  def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
    pair = metadata["pair"]
    for source, prefix in ((pair, "btcgate_d_"), (self.btc_pair(), "btc_d_")):
      labels = self.daily_labels(source, prefix)
      if labels is not None:
        dataframe = merge_informative_pair(dataframe, labels, self.timeframe, "1d", ffill=True)
        dataframe = dataframe.rename(columns={f"{col}_1d": col for col in labels.columns if col != "date"})
    candles_1h = self.dp.get_pair_dataframe(pair=pair, timeframe="1h")
    if candles_1h is not None and not candles_1h.empty:
      rolling = btcgate_compute_turbulence_rolling(
        candles_1h.set_index("date")[["close", "volume"]].astype(float), self.funding(pair)
      )
      rolling = rolling[["btcgate_r_turb"]].reset_index()
      dataframe = merge_informative_pair(dataframe, rolling, self.timeframe, "1h", ffill=True)
      dataframe = dataframe.rename(columns={"btcgate_r_turb_1h": "btcgate_r_turb"})
    dataframe["btcgate_fomc"] = btcgate_fomc_flag(dataframe["date"])["btcgate_fomc"].to_numpy()
    dataframe["btcgate_lock"] = (
      0
      if self.ann is None
      else btcgate_ann_flag(dataframe["date"], pair.split("/")[0], self.ann)["btcgate_lock"].to_numpy()
    )
    for col in ("btcgate_d_turb", "btcgate_d_trend", "btcgate_r_turb", "btc_d_turb", "btc_d_trend", "btc_d_risk"):
      if col not in dataframe.columns:
        dataframe[col] = np.nan
    return dataframe

  def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
    # placeholder signals: your own entry logic goes here
    sma20 = dataframe["close"].rolling(20).mean()
    dataframe.loc[(dataframe["close"] > sma20) & (dataframe["volume"] > 0), ["enter_long", "enter_tag"]] = (
      1,
      "example_long",
    )
    dataframe.loc[(dataframe["close"] < sma20) & (dataframe["volume"] > 0), ["enter_short", "enter_tag"]] = (
      1,
      "example_short",
    )
    locked = dataframe["btcgate_lock"] == 1
    if self.ann_cfg["block_longs"]:
      dataframe.loc[locked, "enter_long"] = 0  # no new longs on a locked coin
    if self.ann_cfg["block_shorts"]:
      dataframe.loc[locked, "enter_short"] = 0
    return dataframe

  def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
    locked = dataframe["btcgate_lock"] == 1  # an exit also stops new entries on that side (conflicting signals)
    if self.ann_cfg["exit_longs"]:
      dataframe.loc[locked, ["exit_long", "exit_tag"]] = (1, "btcgate_lock")
    if self.ann_cfg["exit_shorts"]:
      dataframe.loc[locked, ["exit_short", "exit_tag"]] = (1, "btcgate_lock")
    return dataframe

  def custom_stake_amount(
    self, pair, current_time, current_rate, proposed_stake, min_stake, max_stake, leverage, entry_tag, side, **kwargs
  ) -> float:
    # half stake while the coin is HIGH turbulence (daily or 24h)
    df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
    if df is None or df.empty:
      return proposed_stake
    last = df.iloc[-1]
    high = (last.get("btcgate_d_turb") == 2) or (last.get("btcgate_r_turb") == 2) or (last.get("btcgate_fomc") == 1)
    stake = proposed_stake * (0.5 if high else 1.0)
    return max(stake, min_stake or 0.0) if pd.notna(stake) else proposed_stake


# check with lookahead-analysis and recursive-analysis after wiring it in
