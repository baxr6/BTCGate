"""live dry run monitor, daily + 1h btcgate labels, probes, ledger and archives. the work is done by
btcgate.engine; this file connects it to freqtrade (pairs, candles, tickers, the probe and test trades)"""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from pandas import DataFrame

from freqtrade.configuration import TimeRange
from freqtrade.enums import CandleType, RunMode
from freqtrade.persistence import Trade
from freqtrade.strategy import IStrategy, stoploss_from_open

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from btcgate import __version__ as BTCGATE_VERSION  # noqa: E402
from btcgate.engine import BTCGateEngine  # noqa: E402

log = logging.getLogger(__name__)


class FreqtradeFeed:
  """what the engine needs from freqtrade: the pairlist, candles, tickers and the bot's settings"""

  def __init__(self, strategy: IStrategy):
    self.s = strategy
    config = strategy.config
    self.data_dir = config["user_data_dir"]
    self.exchange = config["exchange"]["name"]
    self.stake = config["stake_currency"]
    self.name = config.get("bot_name")

  def whitelist(self) -> list[str]:
    return self.s.dp.current_whitelist()

  def config_pairs(self) -> list[str]:
    return self.s.config.get("exchange", {}).get("pair_whitelist", [])

  def blacklist(self) -> list[str]:
    return self.s.config.get("exchange", {}).get("pair_blacklist", [])

  def timerange(self):
    configured = self.s.config.get("timerange")
    return TimeRange.parse_timerange(configured) if isinstance(configured, str) else configured

  def candles(self, pair: str, timeframe: str) -> DataFrame:
    return self.s.dp.get_pair_dataframe(pair=pair, timeframe=timeframe)

  def funding_candles(self, pair: str) -> DataFrame:
    return self.s.dp.get_pair_dataframe(pair=pair, timeframe="1h", candle_type=CandleType.FUNDING_RATE)

  def analyzed(self, pair: str) -> DataFrame:
    return self.s.dp.get_analyzed_dataframe(pair, self.s.timeframe)[0]

  def ticker(self, pair: str) -> dict:
    return self.s.dp.ticker(pair)

  def tickers(self) -> dict:
    return self.s.dp._exchange.get_tickers(cached=True)

  def markets(self) -> dict:
    return self.s.dp._exchange.markets

  def fetch_ohlcv(self, pair: str, timeframe: str, limit: int) -> list:
    return self.s.dp._exchange._api.fetch_ohlcv(pair, timeframe, limit=limit)

  def own_trades(self) -> list:
    return Trade.get_open_trades()


class BTCGateMonitor(IStrategy):
  INTERFACE_VERSION = 3

  def version(self) -> str:
    return f"BTCGateMonitor {BTCGATE_VERSION}"
  timeframe = "5m"
  can_short = True
  process_only_new_candles = True
  startup_candle_count = BTCGateEngine.STARTUP
  minimal_roi = {"0": 100.0}  # no ROI: probes exit on time
  stoploss = -0.99  # leverage 1 + fixed-horizon probes, emergency only
  use_exit_signal = True  # freqtrade only calls custom_exit when this is True, exit columns stay 0
  use_custom_stoploss = True  # only test trades set one, everything else keeps stoploss -0.99
  probe_hold_days = 7
  plot_config = {
    "main_plot": {},
    "subplots": {
      "turbulence": {"btcgate_d_turb": {"color": "red"}, "btcgate_r_turb": {"color": "orange"}},
      "z-scores": {
        "btcgate_d_vol_z": {"color": "blue"},
        "btcgate_d_fund_z": {"color": "purple"},
        "btcgate_r_vol_z": {"color": "cyan"},
        "btcgate_r_fund_z": {"color": "magenta"},
        "btcgate_f_vol_z": {"color": "orange"},
        "btcgate_f_oi_z": {"color": "brown"},
      },
      "direction": {"btcgate_d_direction_score": {"color": "green"}, "btcgate_d_direction_n": {"color": "grey"}},
      "locks": {"btcgate_lock_kind": {"color": "black"}},
    },
  }

  def bot_start(self, **kwargs) -> None:
    live = self.dp.runmode in (RunMode.LIVE, RunMode.DRY_RUN)
    backtest = self.dp.runmode in (RunMode.BACKTEST, RunMode.HYPEROPT)
    self.engine = BTCGateEngine(FreqtradeFeed(self), self.config.get("btcgate"), live, backtest)
    self.engine.btcgate_start()

  def informative_pairs(self):
    pairs, engine, btc = self.dp.current_whitelist(), getattr(self, "engine", None), BTCGateEngine.BTC
    needed = [(pair, "1d") for pair in pairs] + [(pair, "1h") for pair in pairs]
    needed += [(pair, "1h", CandleType.FUNDING_RATE) for pair in pairs]
    if getattr(engine, "fast_on", False):
      needed += [(pair, "15m") for pair in pairs]
    if getattr(engine, "dir_on", False) and btc not in pairs:
      needed += [(btc, "1h")]
    if getattr(engine, "test_on", False):
      needed += [(pair, "4h") for pair in pairs] + [(btc, timeframe) for timeframe in ("1d", "1h") if btc not in pairs]
    return needed

  def bot_loop_start(self, current_time: datetime, **kwargs) -> None:
    self.engine.btcgate_loop()

  def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
    return self.engine.btcgate_indicators(dataframe, metadata["pair"])

  def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
    dataframe["enter_long"], dataframe["enter_short"], dataframe["enter_tag"] = 0, 0, ""
    if not self.engine.probes_on:
      return self.btcgate_test_entries(dataframe, metadata["pair"]) if self.engine.test_trades else dataframe
    first_bar_of_day = (dataframe["date"].dt.hour == 0) & (dataframe["date"].dt.minute == 0)
    high = dataframe["btcgate_d_turb"] == 2
    probe_up = first_bar_of_day & high & (dataframe["btcgate_d_direction"] == 1)
    probe_down = first_bar_of_day & high & (dataframe["btcgate_d_direction"] == -1)
    dataframe.loc[probe_up, ["enter_long", "enter_tag"]] = (1, "probe_high_up")
    dataframe.loc[probe_down, ["enter_short", "enter_tag"]] = (1, "probe_high_down")
    return self.btcgate_test_entries(dataframe, metadata["pair"]) if self.engine.test_trades else dataframe

  def btcgate_test_entries(self, dataframe: DataFrame, pair: str) -> DataFrame:
    """dry trade for this candle's ledger signal unless a probe fires"""
    signal = self.engine._live_sig.get(pair)
    last = dataframe.index[-1]
    if not signal or signal[0] != dataframe.at[last, "date"].to_pydatetime() or dataframe.at[last, "enter_tag"]:
      return dataframe
    priority = (
      "ann_short_delist",
      "ann_short_okx_delist",
      "ann_short_tag",
      "fdir_catchup_base",
      "fdir_catchup",
      "core64",
      "breakdown",
      "random",
    )
    tradable = [item for item in signal[1] if item[0] in priority]  # warnings are scored, not traded
    if not tradable:
      return dataframe
    tag, side = sorted(tradable, key=lambda item: priority.index(item[0]))[0]
    dataframe.loc[last, ["enter_long" if side == 1 else "enter_short", "enter_tag"]] = (1, f"t_{tag}")
    return dataframe

  def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
    dataframe["exit_long"], dataframe["exit_short"] = 0, 0
    return dataframe

  def btcgate_trade_barrier(self, trade) -> float | None:
    """barrier for a test trade, 2x the 1h atr% of its signal candle"""
    if not (trade.enter_tag or "").startswith("t_"):
      return None
    if trade.enter_tag.startswith("t_ann_short"):  # fixed +15 % stop, survives restarts
      return BTCGateEngine.TEST_ATR_MULT * BTCGateEngine.ANN_SHORT_ATR
    barrier = trade.get_custom_data("barrier")
    if barrier is None:
      signal = self.engine._live_sig.get(trade.pair)
      if signal is not None:
        atr = signal[2]
      else:  # after a restart: the signal candle's ATR from the analyzed frame
        df, _ = self.dp.get_analyzed_dataframe(trade.pair, self.timeframe)
        if df is None or "t_atr_pct" not in df.columns:
          return BTCGateEngine.TEST_ATR_MULT * 0.02  # unknown until the frame is ready, not saved
        prev = df[df["date"] <= trade.open_date_utc - timedelta(minutes=5)]
        atr = prev["t_atr_pct"].iloc[-1] if len(prev) else np.nan
        if pd.isna(atr):
          return BTCGateEngine.TEST_ATR_MULT * 0.02
      barrier = BTCGateEngine.TEST_ATR_MULT * float(atr)
      trade.set_custom_data("barrier", barrier)
    return float(barrier)

  def custom_stoploss(self, pair, trade, current_time, current_rate, current_profit, after_fill, **kwargs):
    barrier = self.btcgate_trade_barrier(trade)
    if barrier is None:
      return None
    return stoploss_from_open(-barrier, current_profit, is_short=trade.is_short, leverage=trade.leverage)

  def custom_exit(self, pair, trade, current_time, current_rate, current_profit, **kwargs):
    barrier = self.btcgate_trade_barrier(trade)
    if barrier is not None:
      if current_profit >= barrier and not (trade.enter_tag or "").startswith("t_ann_short"):  # stop only
        return "t_tp"
      if current_time - trade.open_date_utc >= BTCGateEngine.TEST_HOLD:
        return "t_24h"
      return None
    if current_time - trade.open_date_utc >= timedelta(days=self.probe_hold_days):
      return "probe_7d"
    return None

  def leverage(self, pair, current_time, current_rate, proposed_leverage, max_leverage, entry_tag, side, **kwargs):
    return 1.0
