"""the monitor's engine: every btcgate label, recorder, ledger signal, alert and telegram command, with no freqtrade in it.
a runner hands it a feed (pairs, candles, tickers, where to keep its data) and calls btcgate_start once, btcgate_loop once
per loop and btcgate_indicators per pair on each new 5m candle. the freqtrade strategy BTCGateMonitor is one such runner"""

from __future__ import annotations

import ctypes
import gc
import hashlib
import html
import json
import logging
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import talib.abstract as ta
from pandas import DataFrame

from btcgate.binance import TF_MINUTES

try:  # glibc: pandas work on ~15 threads grows one malloc arena each and RSS never shrinks (nexusforge OOM 30/09)
  _LIBC = ctypes.CDLL("libc.so.6")
  _LIBC.mallopt(-8, 2)  # M_ARENA_MAX = 2
except OSError:
  _LIBC = None
from btcgate.alerts import HELP as HELP_TEXT
from btcgate import (
  BTCGateConfig,
  btcgate_compute_all,
  BINANCE_FORCE_ORDERS,
  BTCGateAlerts,
  BTCGateCommands,
  BTCGateLiqRecorder,
  btcgate_bn_funding_load,
  btcgate_bn_funding_sync,
  btcgate_bn_history,
  btcgate_bn_listed,
  btcgate_bn_symbol,
  btcgate_bn_symbols,
  btcgate_bn_load,
  btcgate_bn_sync,
  btcgate_contested,
  btcgate_forced,
  btcgate_taker_history,
  btcgate_taker_load,
  btcgate_taker_sync,
  btcgate_dvol_flag,
  btcgate_liq_symbol,
  btcgate_dvol_load,
  btcgate_dvol_sync,
  btcgate_fomc_flag,
  btcgate_buyback_load,
  btcgate_tradfi,
  btcgate_buyback_sync,
  btcgate_buyback_text,
  btcgate_unlock_flag,
  btcgate_unlock_load,
  btcgate_unlock_sync,
  btcgate_us_open_flag,
  btcgate_compute_turbulence_rolling,
  btcgate_fetch_coinalyze,
  btcgate_fetch_coinalyze_liquidations,
  btcgate_funding_per_8h,
  btcgate_funding_series,
  btcgate_hl_archive,
  EfficacyConfig,
  btcgate_efficacy_outcomes,
  btcgate_daily_metric,
  btcgate_efficacy_status_v2,
  btcgate_ann_flag,
  btcgate_ann_load,
  btcgate_ann_locks,
  btcgate_ann_parse,
  btcgate_ann_sync,
  btcgate_fast_dir,
  btcgate_fast_oi,
  btcgate_oi_change,
  btcgate_call_activate,
  btcgate_call_check,
  btcgate_call_outcome,
  btcgate_call_parse,
  btcgate_call_price_at,
  btcgate_call_random,
  btcgate_risk_features,
  btcgate_risk_prob,
  btcgate_fast_volume,
  btcgate_oi_history,
  btcgate_oi_load,
  btcgate_oi_sync,
  btcgate_settings,
  __version__ as BTCGATE_VERSION,
)
from btcgate.db import btcgate_db
from btcgate.reads import BTCGateReads, btcgate_count
from btcgate.book import (
  btcgate_book_alert,
  btcgate_book_closes,
  btcgate_book_fetch,
  btcgate_book_login,
  btcgate_book_own,
  btcgate_book_positions,
  btcgate_book_stats,
  btcgate_book_text,
  btcgate_book_trades,
)
from btcgate.news import btcgate_news_names, btcgate_news_sync
from btcgate.scanner import (
  APPROACH_RANKS,
  STRUCTURAL,
  btcgate_blacklist_reviewable,
  btcgate_blacklisted,
  btcgate_recovery_checks,
  btcgate_recovery_text,
  btcgate_scan_approaching,
  btcgate_scan_cutoff,
  btcgate_scan_known,
  btcgate_scan_labels,
  btcgate_scan_new,
  btcgate_scan_reason,
  btcgate_scan_shape_text,
  btcgate_scan_size_shape,
  btcgate_scan_text,
)

log = logging.getLogger(__name__)
VISION = "/freqtrade/user_data/data/binance/vision"
FAPI = "https://fapi.binance.com"
DAILY_COLS = [
  "btcgate_turb",
  "btcgate_vol_z",
  "btcgate_fund_z",
  "btcgate_risk_level",
  "btcgate_direction_score",
  "btcgate_direction",
  "btcgate_direction_n",
  "btcgate_trend",
  "btcgate_vol",
  "btcgate_risk",
  "btcgate_liq_imb",
  "btcgate_crowd_z",
  "btcgate_taker_z",
]


def btcgate_get_json(url: str):
  try:
    with urllib.request.urlopen(url, timeout=30) as response:
      return json.loads(response.read())
  except Exception:
    return None


class BTCGateFeeder:
  """daily external data in a background thread, readers never wait"""

  def __init__(self):
    self.lock = threading.Lock()
    self.data: dict[str, DataFrame] = {}  # base -> daily frame (taker_share, gls, liq_long, liq_short, oi_value)
    self.funding: dict[str, DataFrame] = {}  # pair -> funding history ('date', rate in 'open'), exchange API
    self.day = None
    self.stamp = 0  # bumps whenever new external data lands, strategy caches key on it
    self.busy = False

  def btcgate_get(self, base: str) -> DataFrame | None:
    with self.lock:
      return self.data.get(base)

  def btcgate_get_funding(self, pair: str) -> DataFrame | None:
    with self.lock:
      return self.funding.get(pair)

  def btcgate_refresh_funding(self, pairs: list[str], exchange: str, days: int = 200) -> dict:
    """funding history per pair via ccxt, live candles only go back ~200"""
    import ccxt

    api = getattr(ccxt, exchange)({"enableRateLimit": True, "options": {"defaultType": "swap"}})
    out, now = {}, int(time.time() * 1000)
    for pair in pairs:
      # page backwards, bybit returns nothing if start is before listing
      rows, until, cutoff = [], None, now - days * 86_400_000
      try:
        for _ in range(20):
          page = api.fetch_funding_rate_history(pair, limit=200, params={"until": until} if until else {})
          page = [(row["timestamp"], row["fundingRate"]) for row in page if row.get("fundingRate") is not None]
          if not page:
            break
          rows += page
          oldest = min(timestamp for timestamp, _ in page)
          if oldest <= cutoff or len(page) < 200:
            break
          until = oldest - 1
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate feeder: funding history failed for {pair}: {e}")
      if rows:
        rates = pd.DataFrame(rows, columns=["ts", "open"]).drop_duplicates("ts").sort_values("ts")
        rates["date"] = pd.to_datetime(rates["ts"], unit="ms", utc=True).dt.floor("1h")
        out[pair] = rates[["date", "open"]].reset_index(drop=True)
    return out

  def btcgate_maybe_refresh(self, bases: list[str], flow: dict, pairs: list[str], exchange: str):
    today = datetime.now(timezone.utc).date()
    if self.busy or self.day == today or time.time() < getattr(self, "retry_at", 0):
      return
    self.busy = True
    threading.Thread(
      target=self.btcgate_refresh, args=(sorted(set(bases)), flow, today, pairs, exchange), daemon=True
    ).start()

  def btcgate_refresh_binance(self, bases, flow) -> dict:
    """flow_source binance, taker share + global long/short accounts"""
    out = {}
    for base in bases:
      parts = []
      if flow["taker"]:
        klines = btcgate_get_json(f"{FAPI}/fapi/v1/klines?symbol={base}USDT&interval=1d&limit=1500")
        if klines:
          taker = pd.DataFrame(klines).iloc[:, [0, 5, 9]]
          taker.columns = ["date", "vol_bn", "taker_bn"]
          taker["date"] = pd.to_datetime(taker["date"], unit="ms", utc=True)
          taker = taker.set_index("date").astype(float)
          parts.append((taker["taker_bn"] / taker["vol_bn"].replace(0, np.nan)).rename("taker_share").to_frame())
      if flow["crowd"]:
        ratios = []
        path = f"{VISION}/metrics_1h/{base}.feather"
        if os.path.exists(path):
          archive = pd.read_feather(path).set_index("date")["count_long_short_ratio"].resample("1D").last()
          ratios.append(archive.rename("gls"))
        live = btcgate_get_json(
          f"{FAPI}/futures/data/globalLongShortAccountRatio?symbol={base}USDT&period=1d&limit=30"
        )
        if live:
          recent = pd.DataFrame(live)
          recent["date"] = pd.to_datetime(recent["timestamp"], unit="ms", utc=True).dt.floor("1D")
          ratios.append(recent.set_index("date")["longShortRatio"].astype(float).rename("gls"))
        if ratios:
          gls = pd.concat(ratios)
          parts.append(gls[~gls.index.duplicated(keep="last")].sort_index().to_frame())
      if parts:
        out[base] = pd.concat(parts, axis=1)
      time.sleep(0.15)
    return out

  def btcgate_refresh(self, bases, flow, today, pairs=None, exchange=None):
    try:
      if flow["funding_history"] and pairs:
        started = time.time()
        history = self.btcgate_refresh_funding(pairs, exchange, int(flow["funding_history_days"]))
        with self.lock:
          self.funding.update(history)
          self.stamp += 1
        log.info(
          f"BTCGate feeder: funding history for {len(history)}/{len(pairs)} pairs in {time.time() - started:.0f}s"
        )
      out, failed = {}, False
      key = flow["coinalyze_api_key"] or os.environ.get("COINALYZE_API_KEY")
      if flow["source"] == "coinalyze":
        # coinalyze venues (or coinalyze_exchanges), crowd is binance + bybit only
        feeds = [
          feed
          for feed, enabled in (
            ("liquidations", flow["liquidations"]),
            ("taker", flow["taker"]),
            ("crowd", flow["crowd"]),
            ("oi", flow["oi"]),
          )
          if enabled
        ]
        if key and feeds:
          exchanges = flow["coinalyze_exchanges"]
          try:
            started = time.time()
            venue_kwargs = {"exchanges": set(exchanges)} if exchanges else {}
            out = btcgate_fetch_coinalyze(bases, key=key, feeds=feeds, **venue_kwargs)
            log.info(f"BTCGate feeder: Coinalyze {feeds} for {len(out)} coins in {time.time() - started:.0f}s")
          except Exception as e:  # noqa: BLE001
            failed = True
            log.warning(f"BTCGate feeder: Coinalyze fetch failed ({e}), keeping the last data, retry in 1 h")
        elif not key:
          log.warning("BTCGate feeder: flow_source=coinalyze but no coinalyze_api_key; flow scores stay NaN")
      else:
        out = self.btcgate_refresh_binance(bases, flow)
        if flow["liquidations"] and key:
          try:
            liqs = btcgate_fetch_coinalyze_liquidations(bases, key=key)
            for base, liq in liqs.items():
              out[base] = liq if base not in out else out[base].join(liq, how="outer")
          except Exception as e:  # noqa: BLE001
            failed = True
            log.warning(f"BTCGate feeder: Coinalyze fetch failed ({e}), keeping the last data, retry in 1 h")
      if failed:  # a failed fetch must not wipe yesterday's flow or mark today done: rows would be rewritten empty
        self.retry_at = time.time() + 3600
        return
      with self.lock:
        self.data = out
        self.day = today
        self.stamp += 1
      log.info(f"BTCGate feeder refreshed {len(out)} coins for {today}")
    finally:
      self.busy = False


def btcgate_merge_informative(dataframe: DataFrame, informative: DataFrame, timeframe: str, timeframe_inf: str) -> DataFrame:
  """freqtrade's merge_informative_pair (ffill, columns suffixed with the timeframe): a closed higher-tf candle lands on
  the first lower-tf candle after it closes, the first rows take the last candle before the frame starts"""
  informative = informative.copy()
  minutes, minutes_inf = TF_MINUTES[timeframe], TF_MINUTES[timeframe_inf]
  if not informative.empty:
    informative["date_merge"] = informative["date"] + pd.to_timedelta(minutes_inf, "m") - pd.to_timedelta(minutes, "m")
  else:
    informative["date_merge"] = informative["date"]
  date_merge = f"date_merge_{timeframe_inf}"
  informative.columns = [f"{col}_{timeframe_inf}" for col in informative.columns]
  dataframe = pd.merge_ordered(dataframe, informative, fill_method="ffill", left_on="date", right_on=date_merge, how="left")
  if len(dataframe) > 1 and len(informative) > 0 and pd.isnull(dataframe.at[0, date_merge]):
    first = dataframe[date_merge].first_valid_index()
    if first:
      before = informative[informative[date_merge] < dataframe.at[first, date_merge]]
      if not before.empty:
        dataframe.loc[: first - 1] = dataframe.loc[: first - 1].fillna(before.iloc[-1])
  return dataframe.drop(date_merge, axis=1)


class BTCGateEngine:
  """feed: whitelist(), config_pairs(), candles(pair, tf), funding_candles(pair), analyzed(pair) (empty frame if none),
  ticker(pair), tickers(), markets(), fetch_ohlcv(pair, tf, limit), own_trades(), blacklist(), timerange(), and the
  attributes data_dir, exchange, stake, name. optional: pairlist() = the pairs the scanner calls "your pairlist" (default
  whitelist()), book_report() = the /book reply (default: this bot's own book and book.bots)"""

  TIMEFRAME = "5m"
  STARTUP = 2450  # 15m fast volume 25 days (2400, binance max 2494), 1d trend 600, 1h rolling 60 days + 1

  def __init__(self, feed, settings: dict | None, live: bool, backtest: bool = False):
    self.feed, self.settings, self.live, self.backtest = feed, settings, live, backtest
    self.feeder = BTCGateFeeder()
    self._reads = BTCGateReads() if live else None  # live: store reads read only the newest rows

  def btcgate_start(self) -> None:
    self.bg, unknown = btcgate_settings(self.settings)
    if self.live:
      log.info(
        f"BTCGate {BTCGATE_VERSION}: freqtrade is now loading {self.STARTUP} candles of history for every"
        " pair. on a first start this takes 15-25 minutes for ~150 pairs (less with config_btcgate_light.json);"
        " nothing is wrong. 'BTCGate ready' is logged when the first loop runs, telegram answers from then on"
      )
    if unknown:
      log.warning(f"BTCGate: unknown settings ignored: {', '.join(unknown)}")
    flow = self.bg["flow"]
    self.gate_cfg = BTCGateConfig(
      trend=self.bg["trend"]["enabled"],
      turbulence=self.bg["turbulence"]["enabled"],
      divergence=False,
      flow_liquidations=flow["liquidations"],
      flow_crowd=flow["crowd"],
      flow_taker=flow["taker"],
    )
    self.roll_on = self.bg["turbulence"]["rolling"]  # rolling 24h, every closed 1h candle
    self.probes_on = self.bg["probes"]["enabled"]
    live = self.live
    self.test_on = self.bg["ledger"]["test_signals"] and live
    self.test_trades = self.test_on and self.bg["ledger"]["test_trades"]
    self._live_sig: dict[str, tuple] = {}
    self.db = os.path.join(self.feed.data_dir, "btcgate_monitor.sqlite")
    self.bn_db = os.path.join(self.feed.data_dir, "btcgate_binance.sqlite")  # binance signal data
    self.src_bn = self.bg["source"]["signals"] == "binance"
    self._src: dict[str, tuple] = {}
    self._cache: dict[str, tuple] = {}
    with btcgate_db(self.db) as con:
      con.execute(
        "create table if not exists daily (date text, pair text, close real, turb int, vol_z real, fund_z real,"
        " risk_level int, direction_score real, direction int, direction_n int, trend int, vol int, risk int,"
        " liq_imb real, crowd_z real, taker_z real, version text, primary key (date, pair))"
      )
      con.execute(
        "create table if not exists calls (id integer primary key, made text, coin text, pair text, side text,"
        " entry real, limit_entry int, stop real, target real, note text, status text, activated text, closed text,"
        " outcome text, exit real, ret real, r real, ret_1h real, ret_4h real, mfe real, mae real, rand_ret real,"
        " rand_r real, ctx text, version text)"
      )
      have = {row[1] for row in con.execute("pragma table_info(calls)")}
      for col, kind in (("user_exit", "real"), ("user_exit_at", "text")):  # /close, added in 2.28.2
        if col not in have:
          con.execute(f"alter table calls add column {col} {kind}")
      con.execute(
        "create table if not exists rolling (date text, pair text, close real, turb int, vol_z real,"
        " fund_z real, version text, primary key (date, pair))"
      )
      con.execute(
        "create table if not exists signals (date text, pair text, tag text, side int, price real, atr_pct real,"
        " c_turb int, c_rturb int, c_trend int, c_direction int, c_direction_score real, c_risk int,"
        " btc_turb int, btc_rturb int, btc_trend int, btc_direction int, btc_risk int,"
        " outcome text, ret real, mfe real, mae real, bars int, version text, primary key (date, pair, tag))"
      )
      if "src" not in {row[1] for row in con.execute("pragma table_info(signals)")}:  # added in 2.20
        con.execute("alter table signals add column src text")
      last = con.execute("select pair, tag, max(date) from signals group by pair, tag").fetchall()
    self._last_sig = {
      (pair, tag): pd.Timestamp(date).to_pydatetime() for pair, tag, date in last
    }  # cooldown survives restarts
    self.alerts = BTCGateAlerts(self.bg["alerts"])
    with btcgate_db(self.db) as con:  # /watch and /unwatch from telegram survive restarts
      con.execute("create table if not exists alert_watch (coin text primary key)")
      self.alerts.coins |= {row[0] for row in con.execute("select coin from alert_watch")}
    self.commands = BTCGateCommands(self.alerts, self.btcgate_command)
    if self.live:  # answer from boot, not from 'ready' ~20 min later
      self.commands.start()
    ann = self.bg["announcements"]
    self.ann_on, self.ann_poll, self.ann_upbit = ann["enabled"], ann["poll_secs"], ann["upbit"]
    self.ann_hacks, self.ann_flags = ann["hacks"], ann["flags"]
    self.news_on, self.news_poll = ann["exploit_news"], ann["news_poll_secs"]
    self._ann_events, self._ann_locked, self._ann_n = None, None, 0
    fast = self.bg["fast"]
    self.fast_on, self.fast_z, self.fast_days = fast["enabled"], fast["vol_z"], fast["vol_days"]
    self.exchange = self.feed.exchange
    self.oi_on = fast["enabled"] and fast["oi"]
    if self.oi_on and self.exchange not in ("bybit", "binance"):
      log.warning(f"BTCGate fast OI: no open interest source for {self.exchange} yet, layer off")
      self.oi_on = False
    self.oi_z, self.oi_days = fast["oi_z"], fast["oi_days"]
    self.dir_on = fast["enabled"] and fast["dir"]
    footprint = self.bg["footprint"]
    self.fp_on, self.fp_cut = fast["enabled"] and footprint["enabled"], footprint["contested_cut"]
    self.forced_on = self.fp_on and footprint["forced"] and self.oi_on  # needs the open interest feed
    with btcgate_db(self.db) as con:  # 15m rows (max z per window), switch-on events kept forever
      con.execute(
        "create table if not exists fast (date text, pair text, vol_z real, vol int, version text, primary key (date, pair))"
      )
      con.execute(
        "create table if not exists fast_events (date text, pair text, layer text, z real, version text, primary key (date, pair, layer))"
      )
      have = {row[1] for row in con.execute("pragma table_info(fast)")}
      for col, kind in (("oi_z", "real"), ("oi", "int")):  # added in 2.12, older dbs get the columns
        if col not in have:
          con.execute(f"alter table fast add column {col} {kind}")
    if self.backtest:  # backtests: external history first
      if self.src_bn:
        self.btcgate_bn_backtest_history()
      if self.oi_on:
        self.btcgate_oi_backtest_history()
      if self.fp_on and not self.src_bn:
        self.btcgate_taker_backtest_history()
    dvol_cfg = self.bg["dvol"]
    self._dvol = None
    if dvol_cfg["enabled"]:
      if self.backtest:  # backtests: history first (about 30 s)
        btcgate_dvol_sync(self.db, dvol_cfg["currency"])
      self._dvol = btcgate_dvol_load(self.db, dvol_cfg["currency"])
    self._unlocks = None
    if self.bg["calendar"]["unlocks"]:
      if self.backtest:  # backtests: schedules first (a few minutes, daily cache)
        btcgate_unlock_sync(self.db)
      self._unlocks = btcgate_unlock_load(self.db)
    if self.ann_on:
      if self.backtest:  # backtests: history first, same events as live
        btcgate_ann_sync(self.db, self.ann_upbit, hacks=self.ann_hacks, flags=self.ann_flags)
      self._ann_events = btcgate_ann_parse(btcgate_ann_load(self.db))
    if self.backtest:  # backtests: external data before indicators
      bases = [pair.split("/")[0] for pair in self.feed.config_pairs()]
      self.feeder.busy = True
      self.feeder.btcgate_refresh(sorted(set(bases)), flow, datetime.now(timezone.utc).date())
    log.info(f"BTCGateMonitor started with BTCGate {BTCGATE_VERSION}: {self.gate_cfg}, flow_source={flow['source']}")
    # start recording liquidations now, not at 'ready' ~20 min later: those are not archived anywhere, so every
    # restart used to lose them for the whole history load. bybit takes the last run's pairs until the pairlist is in
    self.btcgate_liq_tick(self.btcgate_last_pairs())

  def btcgate_loop(self) -> None:
    """once per bot loop: background refreshes and recorders"""
    pairs = self.feed.whitelist()
    self.btcgate_memory_tick()
    if not getattr(self, "_ready", False):
      self._ready = True
      alerts = "on" if self.alerts.on else ("SETUP MODE: message the bot to get your chat id" if self.alerts.setup else "off")
      log.info(f"BTCGate ready: {len(pairs)} pairs, telegram {alerts}")
    self.btcgate_ann_tick(pairs)
    if self.live:
      self.commands.start()
    self.btcgate_unlock_tick()
    self.btcgate_buyback_tick()
    self.btcgate_dvol_tick()
    self.btcgate_liq_tick(pairs)
    self.btcgate_taker_tick(pairs)
    self.btcgate_oi_tick(pairs)
    self.btcgate_hl_tick()
    self.btcgate_efficacy_tick()
    self.btcgate_calls_tick()
    self.btcgate_scan_tick()
    self.btcgate_book_tick()
    self.feeder.btcgate_maybe_refresh(
      [pair.split("/")[0] for pair in pairs], self.bg["flow"], pairs, self.feed.exchange
    )

  def btcgate_indicators(self, dataframe: DataFrame, pair: str) -> DataFrame:
    """every btcgate column on the 5m frame of one pair (live: also logs to the db)"""
    daily = self.btcgate_daily(pair)
    if daily is not None:
      daily = daily.rename(
        columns={col: col.replace("btcgate_", "btcgate_d_") for col in daily.columns if col != "date"}
      )
      dataframe = btcgate_merge_informative(dataframe, daily, "5m", "1d")
      dataframe = dataframe.rename(columns={f"{col}_1d": col for col in daily.columns if col != "date"})
    if self.roll_on:
      rolling = self.btcgate_rolling(pair)
      if rolling is not None:
        dataframe = btcgate_merge_informative(dataframe, rolling, "5m", "1h")
        dataframe = dataframe.rename(columns={f"{col}_1h": col for col in rolling.columns if col != "date"})
    for col in (
      "btcgate_d_turb",
      "btcgate_d_direction",
      "btcgate_d_direction_score",
      "btcgate_d_direction_n",
      "btcgate_d_vol_z",
      "btcgate_d_fund_z",
      "btcgate_r_turb",
      "btcgate_r_vol_z",
      "btcgate_r_fund_z",
    ):
      if col not in dataframe.columns:
        dataframe[col] = np.nan
    if self.bg["calendar"]["fomc"]:
      fomc = btcgate_fomc_flag(dataframe["date"])
      dataframe["btcgate_fomc"], dataframe["btcgate_fomc_hours"] = (
        fomc["btcgate_fomc"].to_numpy(),
        fomc["btcgate_fomc_hours"].to_numpy(),
      )
    if self.bg["dvol"]["enabled"] and self._dvol is not None:
      dvol_cfg = self.bg["dvol"]
      dvol = btcgate_dvol_flag(dataframe["date"], self._dvol, dvol_cfg["hours"], dvol_cfg["jump"])
      dataframe["btcgate_dvol_6h"], dataframe["btcgate_dvol_jump"] = (
        dvol["btcgate_dvol_6h"].to_numpy(),
        dvol["btcgate_dvol_jump"].to_numpy(),
      )
    if self.bg["calendar"]["us_open"]:
      dataframe["btcgate_us_open"] = btcgate_us_open_flag(dataframe["date"])["btcgate_us_open"].to_numpy()
    if self.bg["calendar"]["unlocks"] and self._unlocks is not None:
      unlock = btcgate_unlock_flag(
        dataframe["date"], pair.split("/")[0], self._unlocks, self.bg["calendar"]["unlock_min"]
      )
      dataframe["btcgate_unlock"], dataframe["btcgate_unlock_days"] = (
        unlock["btcgate_unlock"].to_numpy(),
        unlock["btcgate_unlock_days"].to_numpy(),
      )
    if self.fast_on:
      dataframe = self.btcgate_fast(dataframe, pair)
    if self.bg["risk"]["enabled"]:
      dataframe["btcgate_risk_prob"] = self.btcgate_risk(dataframe, pair)
    if self.ann_on and self._ann_events is not None:
      lock = btcgate_ann_flag(dataframe["date"], pair.split("/")[0], self._ann_events, 5)
      dataframe["btcgate_lock"], dataframe["btcgate_lock_kind"] = (
        lock["btcgate_lock"].to_numpy(),
        lock["btcgate_lock_kind"].to_numpy(),
      )
    if self.test_on:
      try:
        dataframe = self.btcgate_test_indicators(dataframe, pair)
        self.btcgate_test_tick(dataframe, pair)
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate test signals failed for {pair}: {e}")
    return dataframe

  # test-signal ledger

  def btcgate_memory_tick(self):
    """return freed heap to the OS every loop; every 10 min log RSS next to python's object count (flat objects with
    climbing RSS = fragmentation, climbing objects = a real leak, named by type)"""
    if _LIBC is not None:
      _LIBC.malloc_trim(0)
    if time.time() - getattr(self, "_mem_t", 0) < 600:
      return
    self._mem_t = time.time()
    keep = set(self.feed.whitelist()) | {self.BTC}  # the volume pairlist rotates: drop coins that left it
    for store in (self._cache, getattr(self, "_src", {}), getattr(self, "_funding_seed", {}), self._live_sig):
      for key in [stored_key for stored_key in store if (stored_key[1] if isinstance(stored_key, tuple) else stored_key) not in keep]:
        del store[key]
    try:
      with open("/proc/self/status") as status_file:
        rss = next(int(line.split()[1]) // 1024 for line in status_file if line.startswith("VmRSS"))
    except (OSError, StopIteration):
      rss = -1
    objs = gc.get_objects()
    counts: dict[str, int] = {}
    for obj in objs:
      counts[type(obj).__name__] = counts.get(type(obj).__name__, 0) + 1
    prev = getattr(self, "_mem_counts", {})
    grew = sorted(((count - prev.get(type_name, 0), type_name) for type_name, count in counts.items()), reverse=True)[:5] if prev else []
    self._mem_counts = counts
    log.info(f"BTCGate memory: rss {rss} MB, {len(objs):,} python objects" + (
      " | grew: " + ", ".join(f"{type_name} +{growth:,}" for growth, type_name in grew) if grew else ""))

  def btcgate_last_pairs(self) -> list[str]:
    """pairs of the last run (latest day in table daily); empty on a first start"""
    try:
      with btcgate_db(self.db) as con:
        return [row[0] for row in con.execute("select pair from daily where date = (select max(date) from daily)")]
    except Exception:  # noqa: BLE001  no table yet
      return []

  EFFICACY_COMPONENTS = (
    ("turbulence HIGH", "btcgate_turb", "lift"),
    ("direction_score", "btcgate_direction_score", "ic"),
    ("liq_imb", "btcgate_liq_imb", "ic"),
    ("crowd_z", "btcgate_crowd_z", "ic"),
    ("taker_z", "btcgate_taker_z", "ic"),
  )
  EFFICACY_REF = ("2022-06-01", "2023-12-31")  # validated reference, monitoring runs from 2024

  def btcgate_efficacy_tick(self):
    """daily efficacy run on this bot's own pairs, weekly status to table efficacy"""
    if not self.bg["efficacy"]["enabled"] or not self.live:
      return
    today = datetime.now(timezone.utc).date()
    if getattr(self, "_eff_day", None) == today or getattr(self, "_eff_busy", False) or self.feeder.day != today:
      return
    frames = {  # daily frames cached per pair (keys that are plain pair strings)
      pair: entry[1]
      for pair, entry in list(self._cache.items())
      if isinstance(pair, str) and entry[1] is not None and len(entry[1]) > 200
    }
    if len(frames) < 20:
      return
    self._eff_day, self._eff_busy = today, True

    def run():
      try:
        parts = []
        for pair, daily in frames.items():
          coin = daily.rename(columns={"btcgate_close": "close", "btcgate_high": "high", "btcgate_low": "low"}).copy()
          if not {"close", "high", "low"} <= set(coin.columns):
            continue
          coin["sym"] = pair
          parts.append(coin)
        efficacy_cfg = EfficacyConfig()
        panel = btcgate_efficacy_outcomes(pd.concat(parts), efficacy_cfg)
        rows, summary = [], []
        for name, col, kind in self.EFFICACY_COMPONENTS:
          if col not in panel.columns or panel[col].notna().sum() < 1000:
            continue
          raw = btcgate_daily_metric(panel, col, kind, 1.0, 2, efficacy_cfg)
          ref = raw[
            (raw.index >= pd.Timestamp(self.EFFICACY_REF[0], tz="UTC"))
            & (raw.index <= pd.Timestamp(self.EFFICACY_REF[1], tz="UTC"))
          ]
          if len(ref) < 60:
            continue
          sign = 1.0 if kind == "lift" or ref.mean() >= 0 else -1.0
          status = btcgate_efficacy_status_v2(raw * sign, self.EFFICACY_REF, efficacy_cfg)
          for week, row in status.iterrows():
            rows.append(
              (
                str(week)[:10],
                name,
                row["status"],
                None if pd.isna(row["rolling"]) else float(row["rolling"]),
                None if pd.isna(row["t"]) else float(row["t"]),
                float(status.attrs["mu0"]),
                int(sign),
                BTCGATE_VERSION,
              )
            )
          last = status.iloc[-1]
          summary.append(f"{name} {last['status']} ({last['rolling']:+.3f}, t {last['t']:.1f})")
        with btcgate_db(self.db) as con:
          con.execute(
            "create table if not exists efficacy (week text, component text, status text, rolling real, t real,"
            " mu0 real, sign int, version text, primary key (week, component))"
          )
          con.executemany("insert or replace into efficacy values (?,?,?,?,?,?,?,?)", rows)
        log.info(f"BTCGate efficacy ({len(frames)} pairs): " + " | ".join(summary))
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate efficacy failed: {e}")
        self._eff_day = None
      finally:
        self._eff_busy = False

    threading.Thread(target=run, daemon=True).start()

  def btcgate_taker_tick(self, pairs: list[str]):
    """live: keep the signal data current. binance-sourced pairs: the just-closed 5m bar for every pair at each 5m step
    (parallel, a few seconds), 15m / 1h / 1d / funding in the background when their bar closes. other pairs: binance
    taker bars for footprint are not available, nothing to fetch"""
    if not self.live:
      return
    now = pd.Timestamp.now(tz="UTC")
    step = now.floor("5min")
    if getattr(self, "_taker_step", None) == step:
      return
    self._taker_step = step
    bn_pairs = [pair for pair in pairs if self.btcgate_src(pair) == "binance"]
    if self.BTC not in bn_pairs and self.btcgate_src(self.BTC) == "binance":
      bn_pairs.append(self.BTC)  # the direction context needs binance BTC
    from concurrent.futures import ThreadPoolExecutor

    def sync(job):
      pair, timeframe = job
      try:
        if timeframe == "funding":
          return btcgate_bn_funding_sync(self.bn_db, pair)
        return btcgate_bn_sync(self.bn_db, pair, timeframe, self.BN_DAYS[timeframe])
      except Exception:  # noqa: BLE001
        return 0

    with ThreadPoolExecutor(8) as pool:
      list(pool.map(sync, [(pair, "5m") for pair in bn_pairs]))
    due = [
      timeframe
      for timeframe, freq in (("15m", "15min"), ("1h", "1h"), ("1d", "1D"), ("funding", "1h"))
      if getattr(self, "_bn_done", {}).get(timeframe) != now.floor(freq)
    ]
    if not due or getattr(self, "_bn_busy", False):
      return
    self._bn_busy = True
    self._bn_done = {
      **getattr(self, "_bn_done", {}),
      **{timeframe: now.floor(freq) for timeframe, freq in (("15m", "15min"), ("1h", "1h"), ("1d", "1D"), ("funding", "1h")) if timeframe in due},
    }

    def background():
      try:
        with ThreadPoolExecutor(4) as pool:
          list(pool.map(sync, [(pair, timeframe) for timeframe in due for pair in bn_pairs]))
      finally:
        self._bn_busy = False

    threading.Thread(target=background, daemon=True).start()

  def btcgate_bn_backtest_history(self):
    """backtests with the binance source: candles (data.vision), funding and open interest for the timerange"""
    timerange = self.feed.timerange()
    start = getattr(timerange, "startdt", None) or pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=90)
    end = getattr(timerange, "stopdt", None) or pd.Timestamp.now(tz="UTC")
    start, end = pd.Timestamp(start).tz_convert("UTC"), pd.Timestamp(end).tz_convert("UTC")
    pairs = list(self.feed.config_pairs())
    pairs += [self.BTC] if self.BTC not in pairs else []
    added = 0
    for pair in pairs:
      if self.btcgate_src(pair) != "binance":
        continue
      for timeframe, days in self.BN_DAYS.items():
        warm = max(pd.Timedelta(days=days), pd.Timedelta(minutes=TF_MINUTES[timeframe] * self.STARTUP))
        added += btcgate_bn_history(self.bn_db, pair, timeframe, start - warm, end)
      btcgate_bn_funding_sync(self.bn_db, pair, start=start - pd.Timedelta(days=self.BN_DAYS["1d"]))
      if self.oi_on:
        added += btcgate_oi_history(self.bn_db, "binance", pair, start - pd.Timedelta(days=self.oi_days + 2), end)
    log.info(f"BTCGate source: binance history {start:%Y-%m-%d}..{end:%Y-%m-%d} for {len(pairs)} pairs, {added} rows")

  def btcgate_liq_tick(self, pairs: list[str]):
    """keep the liquidation recorders running (live / dry run): bybit on the whitelist when the bot trades bybit,
    binance (all symbols) when signals come from binance, okx / gate (all symbols) when switched on"""
    if not self.bg["liquidations"]["record"] or not self.live:
      return
    if self.exchange == "bybit" and pairs:  # first start: no pairs yet, bybit joins at the first loop
      if getattr(self, "_liq", None) is None:
        self._liq = BTCGateLiqRecorder(self.db)
      self._liq.set_symbols([btcgate_liq_symbol(pair) for pair in pairs])
    if self.src_bn or self.exchange == "binance":
      if getattr(self, "_liq_bn", None) is None:
        self._liq_bn = BTCGateLiqRecorder(self.db, BINANCE_FORCE_ORDERS, venue="binance")
      self._liq_bn.set_symbols(["ALL"])
    for venue in ("okx", "gate"):
      if self.bg["liquidations"].get(venue):
        if getattr(self, f"_liq_{venue}", None) is None:
          setattr(self, f"_liq_{venue}", BTCGateLiqRecorder(self.db, venue=venue))
        getattr(self, f"_liq_{venue}").set_symbols(["ALL"])

  def btcgate_dvol_tick(self):
    """pull new dvol hours every 5 minutes in the background, log when the 6h jump switches on"""
    dvol_cfg = self.bg["dvol"]
    if not dvol_cfg["enabled"] or not self.live:
      return
    if time.time() - getattr(self, "_dvol_t", 0) < 300 or getattr(self, "_dvol_busy", False):
      return
    self._dvol_t, self._dvol_busy = time.time(), True

    def run():
      try:
        btcgate_dvol_sync(self.db, dvol_cfg["currency"])
        self._dvol = btcgate_dvol_load(self.db, dvol_cfg["currency"])
        now = pd.Series([pd.Timestamp.now(tz="UTC").floor("5min") - pd.Timedelta(minutes=5)])
        jump_on = int(btcgate_dvol_flag(now, self._dvol, dvol_cfg["hours"], dvol_cfg["jump"])["btcgate_dvol_jump"].iloc[0])
        if jump_on and not getattr(self, "_dvol_on", 0):
          log.warning(
            f"BTCGate dvol: {dvol_cfg['currency']} DVOL up {dvol_cfg['jump']:.0%}+ in {dvol_cfg['hours']}h, big moves more likely"
          )
        self._dvol_on = jump_on
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate dvol: refresh failed ({e})")
      finally:
        self._dvol_busy = False

    threading.Thread(target=run, daemon=True).start()

  def btcgate_buyback_tick(self):
    """refresh holder revenue (buybacks, staking payouts) once a day in the background, for the scanner"""
    if not self.bg["scanner"]["buyback"] or not self.live:
      return
    if time.time() - getattr(self, "_buyback_t", 0) < 3600 or getattr(self, "_buyback_busy", False):
      return
    self._buyback_t, self._buyback_busy = time.time(), True

    def run():
      try:
        if btcgate_buyback_sync(self.db):
          log.info(f"BTCGate buybacks: {len(btcgate_buyback_load(self.db))} coins loaded")
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate buybacks: refresh failed ({e})")
      finally:
        self._buyback_busy = False

    threading.Thread(target=run, daemon=True).start()

  def btcgate_unlock_tick(self):
    """refresh the unlock schedules once a day in the background (about 370 files)"""
    if not self.bg["calendar"]["unlocks"] or not self.live:
      return
    if time.time() - getattr(self, "_unlock_t", 0) < 3600 or getattr(self, "_unlock_busy", False):
      return
    self._unlock_t, self._unlock_busy = time.time(), True

    def run():
      try:
        if btcgate_unlock_sync(self.db) or self._unlocks is None or not len(self._unlocks):
          self._unlocks = btcgate_unlock_load(self.db)
          log.info(
            f"BTCGate unlocks: {int((self._unlocks['size'] >= self.bg['calendar']['unlock_min']).sum())} big unlocks loaded"
          )
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate unlocks: refresh failed ({e})")
      finally:
        self._unlock_busy = False

    threading.Thread(target=run, daemon=True).start()

  def btcgate_news_poll(self) -> list[dict]:
    """exploit headlines every news_poll_secs (coin names from DeFiLlama, refreshed daily), returns the new rows"""
    if not self.news_on or time.time() - getattr(self, "_news_t", 0) < self.news_poll:
      return []
    self._news_t = time.time()
    if time.time() - getattr(self, "_news_names_t", 0) > 86400:
      self._news_names = btcgate_news_names() or getattr(self, "_news_names", {})
      self._news_names_t = time.time()
    stake = self.feed.stake
    symbols = {re.sub(r"^1000+", "", market["base"]).upper() for market in self.feed.markets().values() if market.get("quote") == stake}
    return btcgate_news_sync(self.db, symbols, getattr(self, "_news_names", {}))

  def btcgate_news_alerts(self, rows: list[dict], pair_of: dict[str, str]) -> None:
    """telegram for fresh exploit headlines (< 6 h old) naming a pairlist or watched coin, once per coin per 6 h"""
    if not rows or not self.alerts.on:
      return
    sent = getattr(self, "_news_sent", {})
    for row in rows:
      coins, headline, feed = (row["title"].split("|") + ["", ""])[:3]
      if time.time() * 1000 - row["t"] > 6 * 3600 * 1000:
        continue
      for coin in [name for name in coins.split(",") if name]:
        if (coin not in pair_of and coin not in self.alerts.coins) or time.time() - sent.get(coin, 0) < 6 * 3600:
          continue
        sent[coin] = time.time()
        text = (f"⚠️ <b>named in exploit news: {html.escape(coin)}</b>\n\n{html.escape(headline)}\n"
                f"<i>{html.escape(feed)}, {pd.Timestamp(row['t'], unit='ms', tz='UTC'):%d %b %H:%M} UTC</i>\n\n"
                "<i>information only, untested: no lock, nothing blocked</i>")
        threading.Thread(target=self.alerts._send, args=(text,), daemon=True).start()
    self._news_sent = sent

  def btcgate_notices(self, coin: str) -> list[str]:
    """information-only notices for a coin: other venues' delistings and ST warnings (30 days), exploit news (7 days)"""
    events = getattr(self, "_ann_events", None)
    if events is None or not len(events):
      return []
    now = pd.Timestamp.now(tz="UTC")
    mine = events[(events["coin"] == coin) & (events["action"] == "on")]
    out = []
    for source, notice_time in mine[mine["kind"].isin(["venue_delist", "venue_perp", "okx_delist"]) & (mine["t"] >= now - pd.Timedelta(days=30))].groupby("src")["t"].max().items():
      out.append(f"delisting notice on {source.split('_')[0].upper()} {notice_time:%d %b} (information, untested)")
    for source, notice_time in mine[(mine["kind"] == "venue_st") & (mine["t"] >= now - pd.Timedelta(days=30))].groupby("src")["t"].max().items():
      out.append(f"ST warning on {source.split('_')[0].upper()} since {notice_time:%d %b} (delisting review, information)")
    news = mine[(mine["kind"] == "exploit_news") & (mine["t"] >= now - pd.Timedelta(days=7))].sort_values("t")
    if len(news):
      last = news.iloc[-1]
      out.append(f"📰 named in exploit news {last['t']:%d %b %H:%M} UTC: {last['title'][:90]} (information, untested)")
    return out

  def btcgate_ann_tick(self, pairs: list[str]):
    """poll exchange announcements every poll_secs (upbit every 5th poll, it rate limits), log new locks"""
    if not self.ann_on or not self.live:
      return
    now = time.time()
    if now - getattr(self, "_ann_t", 0) < self.ann_poll or getattr(self, "_ann_busy", False):
      return
    self._ann_t, self._ann_busy = now, True
    self._ann_n += 1
    upbit = self.ann_upbit and (self._ann_n % 5 == 1)

    def run():
      try:
        n_new = btcgate_ann_sync(self.db, upbit, hacks=self.ann_hacks, flags=self.ann_flags)
        news = self.btcgate_news_poll()
        if n_new or news or self._ann_locked is None:
          self._ann_events = btcgate_ann_parse(btcgate_ann_load(self.db))
        pair_of = {re.sub(r"^1000+", "", pair.split("/")[0]): pair for pair in pairs}
        self.btcgate_news_alerts(news, pair_of)
        locks = {coin: lock for coin, lock in btcgate_ann_locks(self._ann_events).items() if coin in pair_of}
        if self._ann_locked is not None:
          for coin in set(locks) - set(self._ann_locked):
            kind, since = locks[coin]
            log.warning(f"BTCGate lock: {pair_of[coin]} {kind} since {since:%Y-%m-%d %H:%M} UTC")
            self.alerts.alert(pair_of[coin], "lock", kind=kind)
        else:
          log.info(f"BTCGate announcements: {len(self._ann_events)} events, {len(locks)} whitelisted pairs locked")
        self._ann_locked = locks
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate announcements failed: {e}")
      finally:
        self._ann_busy = False

    threading.Thread(target=run, daemon=True).start()

  LIQ_TABLES = (  # table, symbol format, sides that mean a LONG was liquidated, contracts (okx / gate)
    ("liquidations_binance", "{c}USDT", ("SELL",), False),
    ("liquidations", "{c}USDT", ("Buy",), False),
    ("liquidations_okx", "{c}-USDT-SWAP", ("long",), True),
    ("liquidations_gate", "{c}_USDT", ("-",), True),  # gate "+" matched okx short liquidations on 29/09
  )
  TURB = {0: "calm", 1: "elevated", 2: "HIGH"}

  def btcgate_call_moment(self, pair: str, price: float) -> tuple:
    """(time, price, note) of the message being handled: a message read late (bot warming up) keeps the time it was sent
    and the 1m close of that minute on the bot's exchange"""
    now = pd.Timestamp.now(tz="UTC")
    sent = getattr(getattr(self, "commands", None), "sent", None)
    if sent and now - pd.Timestamp(sent, unit="s", tz="UTC") > pd.Timedelta(seconds=60):
      when = pd.Timestamp(sent, unit="s", tz="UTC")
      then = btcgate_call_price_at(btcgate_bn_symbol(pair), when, btcgate_get_json, self.exchange)
      if then:
        return when, then, f" (read late: logged at your send time {when:%H:%M} UTC and the price then)"
    return now, price, ""

  def btcgate_call_close(self, arg: str) -> str:
    """/close COIN or /close ID: your exit at this moment's price; the call is scored to it"""
    with btcgate_db(self.db) as con:
      if arg.isdigit():
        row = con.execute("select id, coin, pair, side, entry, status from calls where id = ? and status in ('open', 'pending')", (int(arg),)).fetchone()
      else:
        coin = re.sub(r"(USDT|/.*)$", "", arg.upper())
        row = con.execute("select id, coin, pair, side, entry, status from calls where coin = ? and status in ('open', 'pending')"
                          " order by id desc limit 1", (coin,)).fetchone()
    if not row:
      return f"no open call for {arg or '?'} (/calls lists them)"
    call_id, coin, pair, side, entry, status = row
    if status == "pending":
      with btcgate_db(self.db) as con:
        con.execute("update calls set status = 'cancelled', closed = ? where id = ?", (str(pd.Timestamp.now(tz="UTC")), call_id))
      return f"call #{call_id} {coin}: the entry was never reached, cancelled"
    try:
      price = float(self.feed.ticker(pair)["last"])
    except Exception:  # noqa: BLE001
      df = self.feed.analyzed(pair)
      price = float(df["close"].iloc[-1]) if len(df) else None
    if price is None:
      return f"{coin}: no price right now, try again"
    when, price, late = self.btcgate_call_moment(pair, price)
    with btcgate_db(self.db) as con:
      con.execute("update calls set user_exit = ?, user_exit_at = ? where id = ?", (price, str(when), call_id))
    ret = (1 if side == "long" else -1) * (price / entry - 1)
    return f"call #{call_id} {coin} {side}: you closed at {price:g} ({ret * 100:+.2f} %){late}. scored next loop against random holds of the same length"

  def btcgate_call_new(self, text: str) -> str:
    """/call COIN long|short [entry] [stop X] [target Y] [#tag note]: log your own call with a snapshot of the readings"""
    if not self.bg["calls"]["enabled"]:
      return "calls are off (settings: calls.enabled)"
    call = btcgate_call_parse(text)
    if isinstance(call, str):
      return call
    pairs = {re.sub(r"^1000+", "", pair.split("/")[0]): pair for pair in self.feed.whitelist()}
    pair = pairs.get(re.sub(r"^1000+", "", call["coin"]))
    if not pair:
      return f"{call['coin']}: not tracked (only this bot's pairlist), can't score it"
    df = self.feed.analyzed(pair)
    price = None
    try:
      price = float(self.feed.ticker(pair)["last"])
    except Exception:  # noqa: BLE001  no ticker: last close
      price = float(df["close"].iloc[-1]) if len(df) else None
    if price is None:
      return f"{call['coin']}: no price yet"
    made, price, late = self.btcgate_call_moment(pair, price)
    entry = call["entry"] or price
    bad = btcgate_call_check(call["side"], entry, call["stop"], call["target"])
    if bad:
      return bad
    ctx = {}
    if len(df):
      last = df.iloc[-1]
      ctx = {column: (None if pd.isna(value) else (float(value) if isinstance(value, (int, float, np.number)) else str(value)))
             for column, value in last.items() if str(column).startswith("btcgate_")}
    with btcgate_db(self.db) as con:
      cursor = con.execute(
        "insert into calls (made, coin, pair, side, entry, limit_entry, stop, target, note, status, ctx, version)"
        " values (?,?,?,?,?,?,?,?,?,?,?,?)",
        (str(made), call["coin"], pair, call["side"], entry, int(call["entry"] is not None), call["stop"],
         call["target"], call["note"], "pending" if call["entry"] is not None else "open", json.dumps(ctx), BTCGATE_VERSION),
      )
      call_id = cursor.lastrowid
    risk = f", stop {call['stop']:g} ({abs(entry / call['stop'] - 1) * 100:.1f} %)" if call["stop"] else ""
    target = f", target {call['target']:g} ({abs(call['target'] / entry - 1) * 100:.1f} %)" if call["target"] else ""
    reward_risk = f", {abs(call['target'] - entry) / abs(entry - call['stop']):.1f}R" if call["stop"] and call["target"] else ""
    when = f"waits up to {self.bg['calls']['pending_hours']:g} h for {entry:g}" if call["entry"] else f"at {entry:g}" + ("" if late else " now")
    warm = "" if ctx else " (bot still warming up: no readings snapshot for this one, it is still scored)"
    return f"call #{call_id}: {call['coin']} {call['side']} {when}{risk}{target}{reward_risk}. scored over {self.bg['calls']['expire_hours']:g} h{late}{warm}"

  def btcgate_calls_tick(self):
    """score open calls once per loop (live / dry run): activation, stop / target / time-out, then the random baseline"""
    cfg = self.bg["calls"]
    if not cfg["enabled"] or not self.live:
      return
    try:
      with btcgate_db(self.db) as con:
        rows = con.execute("select id, made, pair, side, entry, limit_entry, stop, target, activated, user_exit, user_exit_at from calls"
                           " where status in ('open', 'pending')").fetchall()
    except Exception:  # noqa: BLE001  table not there yet
      return
    horizon = int(cfg["expire_hours"] * 12)
    for call_id, made, pair, side, entry, limit_entry, stop, target, activated, user_exit, user_exit_at in rows:
      bars = self.btcgate_candles(pair, "5m")
      if bars is None or bars.empty:
        continue
      bars = bars[["date", "open", "high", "low", "close"]].reset_index(drop=True)
      made_ts = pd.Timestamp(made)
      start = btcgate_call_activate(bars, made_ts, entry, bool(limit_entry), cfg["pending_hours"])
      if start is None:
        if limit_entry and pd.Timestamp.now(tz="UTC") > made_ts + pd.Timedelta(hours=cfg["pending_hours"]):
          with btcgate_db(self.db) as con:
            con.execute("update calls set status = 'missed', closed = ? where id = ?", (str(pd.Timestamp.now(tz="UTC")), call_id))
        continue
      hold = horizon
      if user_exit is not None:  # /close: score to your exit, unless the stop / target came first
        last = bars.index[bars["date"] <= pd.Timestamp(user_exit_at).floor("5min")]
        hold = max(1, int(last[-1]) - start + 1) if len(last) else 1
      result = btcgate_call_outcome(bars, start, side, entry, stop, target, hold)
      if user_exit is not None and (result is None or result["outcome"] == "time"):
        sign = 1 if side == "long" else -1
        base = result or {"mfe": None, "mae": None, "ret_1h": None, "ret_4h": None, "bars": hold}
        ret = sign * (user_exit / entry - 1)
        result = {**base, "outcome": "closed", "exit": float(user_exit), "ret": ret,
               "r": ret / (abs(entry - stop) / entry) if stop else None}
      horizon_used = hold
      with btcgate_db(self.db) as con:
        if not activated:
          con.execute("update calls set status = 'open', activated = ? where id = ?", (str(bars.at[start, "date"]), call_id))
        if result is None:
          continue
        random_baseline = btcgate_call_random(bars, bars.at[start, "date"].floor("D"), side,
                                  abs(entry - stop) / entry if stop else None, abs(target - entry) / entry if target else None,
                                  horizon_used, int(cfg["random_n"]), seed=call_id) or {}
        con.execute(
          "update calls set status = 'closed', closed = ?, outcome = ?, exit = ?, ret = ?, r = ?, ret_1h = ?, ret_4h = ?,"
          " mfe = ?, mae = ?, rand_ret = ?, rand_r = ? where id = ?",
          (str(bars.at[min(start + result["bars"] - 1, len(bars) - 1), "date"]), result["outcome"], result["exit"], result["ret"], result["r"],
           result["ret_1h"], result["ret_4h"], result["mfe"], result["mae"], random_baseline.get("rand_ret"), random_baseline.get("rand_r"), call_id),
        )

  def btcgate_calls_list(self) -> str:
    with btcgate_db(self.db) as con:
      live = con.execute("select id, coin, side, entry, stop, target, status from calls where status in ('open', 'pending')"
                         " order by id").fetchall()
      done = con.execute("select id, coin, side, outcome, ret, r, rand_ret from calls where status = 'closed'"
                         " order by id desc limit 5").fetchall()
    lines = [f"#{call_id} {coin} {side} @{entry:g} {status}" + (f" stop {stop:g}" if stop else "") + (f" target {target:g}" if target else "")
             for call_id, coin, side, entry, stop, target, status in live] or ["no open calls"]
    lines += ["last closed:"] + [f"#{call_id} {coin} {side}: {outcome} {ret * 100:+.1f} %" + (f" ({r_multiple:+.1f}R)" if r_multiple is not None else "")
                                 + (f" vs random {rand_ret * 100:+.1f} %" if rand_ret is not None else "") for call_id, coin, side, outcome, ret, r_multiple, rand_ret in done]
    return "\n".join(lines)

  def btcgate_calls_stats(self) -> str:
    with btcgate_db(self.db) as con:
      calls = pd.read_sql("select made, note, ret, r, rand_ret, rand_r from calls where status = 'closed'", con)
    if calls.empty:
      return "no closed calls yet"
    calls = calls.dropna(subset=["ret", "rand_ret"])
    calls["edge"] = calls["ret"] - calls["rand_ret"]
    day = calls.groupby(pd.to_datetime(calls["made"], format="ISO8601", utc=True).dt.floor("D"))["edge"].mean()
    tstat = day.mean() / (day.std(ddof=1) / np.sqrt(len(day))) if len(day) > 2 and day.std(ddof=1) > 0 else float("nan")
    out = [f"closed calls {len(calls)} on {len(day)} days | win {(calls['ret'] > 0).mean() * 100:.0f} %",
           f"mean return {calls['ret'].mean() * 100:+.2f} % vs random {calls['rand_ret'].mean() * 100:+.2f} %"
           f" -> edge {calls['edge'].mean() * 100:+.2f} % per call, t {tstat:.1f} by day (>= 2 on >= 20 days = real)"]
    if calls["r"].notna().any():
      out.append(f"mean R {calls['r'].mean():+.2f} vs random {calls['rand_r'].mean():+.2f}")
    calls["tag"] = calls["note"].str.extract(r"(#\w+)")[0].fillna("(no tag)")
    for tag, group in calls.groupby("tag"):
      out.append(f"{tag}: {len(group)} calls, edge {group['edge'].mean() * 100:+.2f} %")
    return "\n".join(out)

  def btcgate_book_report(self, alert: bool = False) -> str:
    """this bot's own book, then every bot in book.bots read through its api; alert=True also stores a row per bot and
    sends alerts that are due"""
    cfg, out = self.bg["book"], []
    self._book_px = getattr(self, "_book_px", {})
    books = [(self.feed.name or "this bot", None)] + [(bot.get("name") or bot.get("host") or bot.get("url", "?"), bot) for bot in cfg["bots"]]
    for name, bot in books:
      try:
        if bot is None:
          trades = getattr(self, "_book_own", [])  # snapshot from the main loop: the trade db is not touched from threads
          stats = btcgate_book_own(trades, btcgate_book_closes(self.feed, sorted({trade["pair"] for trade in trades}), self._book_px))
        else:
          positions = btcgate_book_positions(btcgate_book_fetch(*btcgate_book_login(bot, self.feed.data_dir)))
          stats = btcgate_book_stats(positions, btcgate_book_closes(self.feed, list(positions.index), self._book_px))
      except Exception as e:  # noqa: BLE001  one unreachable bot never stops the others
        out.append(f"<b>{html.escape(name)}</b>: not readable ({type(e).__name__}: {html.escape(str(e))[:80]})")
        continue
      out.append(btcgate_book_text(name, stats))
      if not alert:
        continue
      now = pd.Timestamp.now(tz="UTC")
      with btcgate_db(self.db) as con:
        con.execute("create table if not exists book (at text, bot text, n int, eff real, sd real, naive_sd real, gross real,"
                    " long real, short real, primary key (at, bot))")
        con.execute("insert or replace into book values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (str(now.floor("h")), name, stats["n"], stats.get("eff"), stats.get("sd"), stats.get("naive_sd"), stats["gross"], stats["long"], stats["short"]))
      why = btcgate_book_alert(stats, cfg["max_swing_usd"], cfg["min_bets"])
      last = getattr(self, "_book_alerted", {}).get(name, 0)
      if why and self.alerts.on and time.time() - last >= cfg["alert_hours"] * 3600:
        self.alerts._send(f"⚖️ BTCGate book — {html.escape(name)}: {why}\n\n" + btcgate_book_text(name, stats))
        self._book_alerted = {**getattr(self, "_book_alerted", {}), name: time.time()}
    return "⚖️ BTCGate book\n\n" + "\n\n".join(out)

  def btcgate_book_tick(self):
    """book concentration (live / dry run): a row per bot every `every_minutes`, alerts, in a background thread"""
    cfg = self.bg["book"]
    if cfg["enabled"] and self.live:
      self._book_own = btcgate_book_trades(self.feed.own_trades())
    if (not cfg["enabled"] or not self.live
        or getattr(self, "_book_busy", False) or time.time() - getattr(self, "_book_t", 0) < cfg["every_minutes"] * 60):
      return
    self._book_busy, self._book_t = True, time.time()

    def run():
      try:
        self.btcgate_book_report(alert=True)
      except Exception as e:  # noqa: BLE001  never touches the bot
        log.warning(f"BTCGate book: {e}")
      finally:
        self._book_busy = False

    threading.Thread(target=run, daemon=True).start()

  def btcgate_scan_tick(self):
    """coin scanner (live / dry run): risk scan every `every_minutes`, recovery list once a day, in a background thread"""
    cfg = self.bg["scanner"]
    if not cfg["enabled"] or not self.live or getattr(self, "_scan_busy", False):
      return
    now = pd.Timestamp.now(tz="UTC")
    risk_due = time.time() - getattr(self, "_scan_t", 0) >= cfg["every_minutes"] * 60
    if not hasattr(self, "_rec_day"):  # the last post day survives a restart (it used to re-post after every restart)
      with btcgate_db(self.db) as con:
        con.execute("create table if not exists scan_seen (coin text, label text, at text, primary key (coin, label))")
        row = con.execute("select at from scan_seen where coin = '_recovery' and label = 'day'").fetchone()
      self._rec_day = pd.Timestamp(row[0]).date() if row else None
    rec_due = now.hour >= cfg["recovery_hour_utc"] and self._rec_day != now.date()
    if not (risk_due or rec_due):
      return
    self._scan_busy = True
    if risk_due:
      self._scan_t = time.time()
    if rec_due:
      self._rec_day = now.date()
      with btcgate_db(self.db) as con:
        con.execute("insert or replace into scan_seen values ('_recovery', 'day', ?)", (str(now),))

    def run():
      try:
        if risk_due:
          text = self.btcgate_scan(full=False)
          if text and self.alerts.on:
            self.alerts._send(text)
        if rec_due:
          text = self.btcgate_recovery()
          if text and self.alerts.on:
            self.alerts._send(text)
      except Exception as e:  # noqa: BLE001  a scan failure never touches the bot
        log.warning(f"BTCGate scanner: {e}")
      finally:
        self._scan_busy = False

    threading.Thread(target=run, daemon=True).start()

  def btcgate_scan_market(self) -> tuple[dict, int, set]:
    """exchange tickers -> {pair: ticker}, the pairlist's last volume rank, whitelisted pairs; keeps ~24 h of ranks"""
    tickers = {pair: ticker for pair, ticker in self.feed.tickers().items() if pair.endswith(f"/{self.feed.stake}") or
               pair.split("/")[-1].startswith(self.feed.stake)}
    ranked = sorted(tickers, key=lambda pair: -(tickers[pair].get("quoteVolume") or 0))
    rank = {pair: i + 1 for i, pair in enumerate(ranked)}
    listed = set(self.feed.pairlist() if hasattr(self.feed, "pairlist") else self.feed.whitelist())
    cutoff = btcgate_scan_cutoff([rank[pair] for pair in listed if pair in rank], len(ranked))
    history = getattr(self, "_scan_ranks", [])
    history = [(stamp, ranks) for stamp, ranks in history if time.time() - stamp <= 26 * 3600] + [(time.time(), rank)]
    self._scan_ranks = history
    return {pair: dict(tickers[pair], rank=rank[pair]) for pair in ranked}, cutoff, listed

  def btcgate_scan(self, full: bool = False) -> str:
    """the risk scan message (only coin / label pairs new in 24 h unless `full`), '' when nothing to post"""
    rows, now = self.btcgate_scan_rows(full)
    return btcgate_scan_text(rows, now, full)

  def btcgate_scan_rows(self, full: bool = False) -> tuple[list[dict], pd.Timestamp]:
    """the scan as rows (coin, pair, labels, r24, spread, r7, vol, rank, listed, reasons, known, extras), largest volume
    first: only coin / label pairs new in 24 h (and remembered as posted) unless `full`"""
    tickers, cutoff, listed = self.btcgate_scan_market()
    cutoff_vol = next((ticker.get("quoteVolume") or 0 for ticker in tickers.values() if ticker["rank"] == cutoff), None)
    old = next((ranks for stamp, ranks in self._scan_ranks if time.time() - stamp >= 20 * 3600), None)
    blacklist = self.feed.blacklist()
    now = pd.Timestamp.now(tz="UTC")
    found, info = {}, {}
    for pair, ticker in tickers.items():
      coin = re.sub(r"^1000+", "", pair.split("/")[0])
      if btcgate_blacklisted(pair, blacklist) or STRUCTURAL.match(coin) or not ticker.get("last") or not ticker.get("low"):
        continue
      on_list = pair in listed
      approaching = btcgate_scan_approaching(ticker["rank"], (old or {}).get(pair), cutoff, on_list, ticker.get("quoteVolume"), cutoff_vol)
      if not (on_list or approaching or ticker["rank"] <= cutoff * APPROACH_RANKS):
        continue
      ret_24h = (ticker.get("percentage") or 0) / 100
      spread = ticker["high"] / ticker["low"] - 1 if ticker.get("high") else 0.0
      daily = self.btcgate_candles(pair, "1d") if on_list else None
      ret_7d, shape = np.nan, ""
      if daily is not None and len(daily) >= 8:
        closes = daily["close"].iloc[:-1] if pd.Timestamp(daily["date"].iloc[-1]) >= now.floor("D") else daily["close"]
        closes = pd.concat([closes, pd.Series([ticker["last"]])], ignore_index=True)
        ret_7d = closes.iloc[-1] / closes.iloc[-8] - 1
        shape = btcgate_scan_shape_text(*btcgate_scan_size_shape(closes))
      labels = btcgate_scan_labels(ret_24h, spread, ret_7d if np.isfinite(ret_7d) else 0.0, approaching)
      if labels:
        found[coin] = labels
        info[coin] = (pair, ticker, ret_24h, spread, ret_7d, on_list, shape)
    with btcgate_db(self.db) as con:
      con.execute("create table if not exists scan_seen (coin text, label text, at text, primary key (coin, label))")
      seen = {(coin, label): pd.Timestamp(seen_at) for coin, label, seen_at in con.execute("select coin, label, at from scan_seen")}
      post = found if full else btcgate_scan_new(found, seen, now)
      if not full:
        con.executemany("insert or replace into scan_seen values (?, ?, ?)", [(coin, label, str(now)) for coin, labels in post.items() for label in labels])
    rows = []
    for coin, labels in sorted(post.items(), key=lambda item: -info[item[0]][1]["quoteVolume"]):
      pair, ticker, ret_24h, spread, ret_7d, on_list, shape = info[coin]
      rows.append({"coin": coin, "pair": pair, "labels": labels, "r24": ret_24h, "spread": spread,
                   "r7": float(ret_7d) if np.isfinite(ret_7d) else None, "vol": ticker["quoteVolume"], "rank": ticker["rank"], "listed": on_list,
                   "reasons": [btcgate_scan_reason(label, ret_24h, spread, ret_7d, ticker["rank"], cutoff) for label in labels],
                   "known": self.btcgate_scan_known_now(pair), "extras": [shape] + self.btcgate_scan_extras(coin, pair)})
    return rows, now

  def btcgate_scan_known_now(self, pair: str) -> list[str]:
    """tested layers from the pair's analyzed dataframe: latest risk_prob, a fast lean / absorb in the last 24 h"""
    try:
      df = self.feed.analyzed(pair)
      if df is None or not len(df):
        return []
      tail = df.tail(288)  # 24 h of 5m candles
      risk_prob = float(df["btcgate_risk_prob"].iloc[-1]) if "btcgate_risk_prob" in df else np.nan
      fired = lambda col: next((str(value) for value in tail.get(col, pd.Series(dtype=str))[::-1] if value), "")  # noqa: E731
      return btcgate_scan_known(risk_prob, fired("btcgate_f_dir_why"), fired("btcgate_f_warn_why"))
    except Exception:  # noqa: BLE001
      return []

  def btcgate_scan_extras(self, coin: str, pair: str) -> list[str]:
    """what else BTCGate knows about the coin: a lock, an unlock within 7 days, notices (delistings, ST warnings, exploit news),
    holder revenue"""
    out = []
    lock = (self._ann_locked or {}).get(coin)
    if lock:
      out.append(f"🔒 {lock[0]} lock since {pd.Timestamp(lock[1]):%d %b}")
    out += self.btcgate_notices(coin)
    try:
      unlocks = btcgate_unlock_load(self.db)
      days = pd.to_datetime(unlocks.loc[unlocks["coin"] == coin, "day"], utc=True)
      soon = days[(days >= pd.Timestamp.now(tz="UTC").floor("D")) & (days <= pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=7))]
      if len(soon):
        out.append(f"token unlock {soon.min():%d %b}")
    except Exception:  # noqa: BLE001
      pass
    if self.bg["scanner"]["buyback"]:
      out.append(btcgate_buyback_text(coin, btcgate_buyback_load(self.db)))
    return [line for line in out if line]

  def btcgate_recovery(self) -> str:
    """coins blocked by a targeted blacklist entry (not a category), trading at least the 24h volume of the quietest coin in
    your pairlist, no lock, no delisting notice in 30 days"""
    floor, rows = self.btcgate_recovery_rows()
    out = [btcgate_recovery_text(row["coin"], row["vol"], row["r7"], row["r30"], row["checks"]) for row in rows]
    out = [line for line in out if line]
    if not out:
      return ""
    head = (f"♻️ BTCGate recovery — {pd.Timestamp.now(tz='UTC'):%Y-%m-%d}\nBlacklisted coins now trading at least ${floor / 1e6:.1f}M "
            "a day (your quietest pairlist coin), blocked by name (not a category like stocks or stablecoins), no lock, no "
            "delisting notice in 30 days, passing at least 6 of the 8 checks. Review by hand, nothing is changed.")
    return "\n".join([head] + out)

  def btcgate_recovery_rows(self) -> tuple[float | None, list[dict]]:
    """the volume floor and every reviewable blacklisted coin's checks: coin, pair, vol, r7, r30, checks, passed (all
    passed counts; the message shows REVIEW_AT and up)"""
    tickers, _, listed = self.btcgate_scan_market()
    floor = min((tickers[pair].get("quoteVolume") or 0 for pair in listed if pair in tickers), default=None)
    if not floor:
      return floor, []
    blacklist = self.feed.blacklist()
    events = getattr(self, "_ann_events", None)
    noticed = set(events.loc[events["t"] >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=30), "coin"]) if events is not None and len(events) else set()
    out = []
    for pair, ticker in tickers.items():
      coin = re.sub(r"^1000+", "", pair.split("/")[0])
      if (ticker.get("quoteVolume") or 0) < floor or not btcgate_blacklist_reviewable(pair, blacklist) or STRUCTURAL.match(coin):
        continue
      if coin in (self._ann_locked or {}) or coin in noticed:
        continue
      api, cols = self.feed, ["date", "open", "high", "low", "close", "volume"]
      hourly = pd.DataFrame(api.fetch_ohlcv(pair, "1h", limit=300), columns=cols).iloc[:-1]  # closed candles only
      daily = pd.DataFrame(api.fetch_ohlcv(pair, "1d", limit=400), columns=cols).iloc[:-1]
      if len(hourly) < 30 or len(daily) < 8:
        continue
      closes = daily["close"]
      move = lambda days: float(closes.iloc[-1] / closes.iloc[-1 - days] - 1) if len(closes) > days else np.nan  # noqa: E731
      checks = btcgate_recovery_checks(hourly, daily)
      out.append({"coin": coin, "pair": pair, "vol": ticker["quoteVolume"], "r7": move(7), "r30": move(30), "checks": checks,
                  "passed": sum(checks.values())})
    return floor, out

  def btcgate_command(self, text: str) -> str:
    """telegram: a coin name -> its current reading, plus /watch /unwatch /watching /locks /version /help"""
    if re.match(r"\s*/call\b", text, re.I):
      return self.btcgate_call_new(text)
    parts = text.upper().replace("/", " /").split()
    if not parts:
      return ""
    if parts[0].lower() == "/close":
      return self.btcgate_call_close(parts[1] if len(parts) > 1 else "")
    if parts[0].lower() == "/calls":
      return self.btcgate_calls_list()
    if parts[0].lower() == "/callstats":
      return self.btcgate_calls_stats()
    if parts[0].lower() == "/book":
      return self.feed.book_report() if hasattr(self.feed, "book_report") else self.btcgate_book_report()
    if parts[0].lower() in ("/scan", "/recovery"):
      if not self.live:
        return "the scanner runs in live / dry run only"
      return (self.btcgate_scan(full=True) if parts[0].lower() == "/scan" else self.btcgate_recovery()) or "nothing flagged right now"
    cmd, arg = parts[0].lower(), (parts[1] if len(parts) > 1 else "")
    if cmd in ("/help", "/start"):
      return HELP_TEXT
    if cmd in ("/version", "version"):
      return f"BTCGate {BTCGATE_VERSION}"
    tracked = sorted({re.sub(r"^1000+", "", pair.split("/")[0]) for pair in self.feed.whitelist()})
    if cmd in ("/coin", "/watch", "/unwatch") and (not arg or arg == "PAGE"):
      page = int(parts[2]) if arg == "PAGE" and len(parts) > 2 else 0
      coins = {
        "/coin": tracked,
        "/watch": [coin for coin in tracked if coin not in self.alerts.coins],
        "/unwatch": sorted(self.alerts.coins),
      }[cmd]
      if not coins:
        return "nothing to pick" if cmd != "/unwatch" else "watch list is empty"
      title = {"/coin": "pick a coin", "/watch": "watch which coin?", "/unwatch": "stop watching which coin?"}[cmd]
      return f"{title} ({len(coins)})", self.alerts.picker(cmd, coins, page)
    if cmd == "/coin":
      return self.btcgate_coin_report(re.sub(r"(USDT|/.*)$", "", arg))
    if cmd in ("/watch", "/unwatch") and arg:
      coin = re.sub(r"(USDT|/.*)$", "", arg)
      with btcgate_db(self.db) as con:
        if cmd == "/watch":
          self.alerts.coins.add(coin)
          con.execute("insert or ignore into alert_watch values (?)", (coin,))
        else:
          self.alerts.coins.discard(coin)
          con.execute("delete from alert_watch where coin = ?", (coin,))
      return f"{'watching' if cmd == '/watch' else 'stopped watching'} {coin}. watch list: {', '.join(sorted(self.alerts.coins)) or 'every pair'}"
    if cmd == "/watching":
      return f"alerts for: {', '.join(sorted(self.alerts.coins)) or 'every pair'} ({', '.join(sorted(self.alerts.signals))})"
    if cmd == "/locks":
      locks = self._ann_locked or {}
      return "locked now:\n" + "\n".join(f"{coin} {kind} since {since:%d/%m %H:%M} UTC" for coin, (kind, since) in sorted(locks.items())) if locks else "no locks on watched pairs"
    return self.btcgate_coin_report(re.sub(r"(USDT|/.*)$", "", parts[0].lstrip("/")))

  def btcgate_coin_report(self, coin: str) -> str:
    pairs = {re.sub(r"^1000+", "", pair.split("/")[0]): pair for pair in self.feed.whitelist()}
    pair = pairs.get(re.sub(r"^1000+", "", coin))
    if not pair:
      return f"{coin}: not tracked (only this bot's pairlist, {len(pairs)} pairs)"
    base = pair.split("/")[0]
    df = self.feed.candles(pair, "5m")
    price = float(df["close"].iloc[-1]) if len(df) else float("nan")
    with btcgate_db(self.db) as con:
      daily = con.execute(
        "select turb, trend, direction_score from daily where pair = ? order by date desc limit 1", (pair,)
      ).fetchone()
      rolling = con.execute("select turb, vol_z, fund_z from rolling where pair = ? order by date desc limit 1", (pair,)).fetchone()
      fast = con.execute("select vol_z, vol, oi_z, oi from fast where pair = ? order by date desc limit 1", (pair,)).fetchone()
      since = int((time.time() - 3600) * 1000)
      longs = shorts = 0.0
      for table, fmt, long_sides, contracts in self.LIQ_TABLES:
        try:
          rows = con.execute(
            f"select l.side, sum(l.size * l.price * {'coalesce(c.mult, 1)' if contracts else '1'}) from {table} l"
            + (" left join (select symbol s2, max(mult) mult from liq_contracts group by symbol) c on c.s2 = l.symbol" if contracts else "")
            + " where l.symbol = ? and l.ts >= ? group by l.side",
            (fmt.format(c=base), since),
          ).fetchall()
        except Exception:  # noqa: BLE001  table not recorded on this setup
          continue
        for side, value in rows:
          if side in long_sides:
            longs += value or 0
          else:
            shorts += value or 0
      sigs = con.execute(
        "select date, tag, outcome, ret from signals where pair = ? order by date desc limit 3", (pair,)
      ).fetchall()
    def turb(value):
      if value is None:
        return "⚪ n/a"
      return {0: "🟢 calm", 1: "🟡 elevated", 2: "🔴 HIGH"}.get(int(value), "⚪ warm-up")

    def z_text(value):
      return "n/a" if value is None else f"{value:+.1f}"

    lines = [f"🪙 <b>{html.escape(base)}</b>  {price:.6g}", ""]
    lines.append(f"🌡 <b>Turbulence</b>  {turb(daily[0] if daily else None)} daily · {turb(rolling[0] if rolling else None)} 24h")
    if daily:
      trend = {1: "🟢 up", 0: "⚪ neutral", -1: "🔴 down"}.get(int(daily[1]) if daily[1] is not None else -9, "⚪ n/a (short history)")
      lean = "n/a" if daily[2] is None else ("🟢 " if daily[2] > 0.25 else "🔴 " if daily[2] < -0.25 else "⚪ ") + f"{daily[2]:+.2f}"
      lines.append(f"📈 <b>Trend</b>  {trend} · lean {lean}")
    if fast:
      vol_text = "🔥 SPIKE" if fast[1] else "quiet"
      oi_text = "🔥 BUILD-UP" if fast[3] else "normal"
      lines.append(f"📊 <b>Volume</b>  {vol_text} (z {z_text(fast[0])}) · <b>OI</b> {oi_text} (z {z_text(fast[2])})")
    lock = (self._ann_locked or {}).get(re.sub(r"^1000+", "", base))
    lines.append(f"🔒 <b>Lock</b>  ⛔ {lock[0]} since {lock[1]:%d/%m %H:%M} UTC" if lock else "🔒 <b>Lock</b>  ✅ none")
    lines += [f"⚠️ {html.escape(notice)}" for notice in self.btcgate_notices(re.sub(r"^1000+", "", base))]
    lines.append(f"💥 <b>Liquidations 1h</b>  longs ${longs:,.0f} · shorts ${shorts:,.0f}")
    if sigs:
      mark = {"tp": "✅", "sl": "❌", "24h": "⏹"}
      name = {"core64": "dip-buy"}
      lines.append("📒 <b>Ledger</b>  " + " · ".join(
        f"{name.get(tag, tag)} {pd.Timestamp(date):%d/%m} " + (f"{mark.get(outcome, outcome)} {ret * 100:+.1f}%" if outcome else "⏳")
        for date, tag, outcome, ret in sigs
      ))
    lines += ["", "<i>BTCGate risk info, not advice</i>"]
    return "\n".join(lines)

  def btcgate_hl_tick(self):
    """hourly hyperliquid snapshot in a background thread"""
    if not self.bg["hl_archive"]["enabled"] or not self.live:
      return
    hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    if getattr(self, "_hl_hour", None) == hour or getattr(self, "_hl_busy", False):
      return
    self._hl_hour, self._hl_busy = hour, True

    def run():
      try:
        n_perps = btcgate_hl_archive(self.db)
        log.info(f"BTCGate Hyperliquid archive: {n_perps} perps for {hour:%Y-%m-%d %H}:00 UTC")
        if n_perps == 0:
          self._hl_hour = None  # retry next loop
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate Hyperliquid archive failed: {e}")
        self._hl_hour = None
      finally:
        self._hl_busy = False

    threading.Thread(target=run, daemon=True).start()

  # signal source: binance twin when listed, else the bot's exchange
  BN_DAYS = {"5m": 10, "15m": 31, "1h": 103, "4h": 410, "1d": 800}  # >= the signals' warm-up (1h: 2450 candles)

  def btcgate_src(self, pair: str) -> str:
    """'binance' or 'exchange' for this pair's signals (rechecked hourly)"""
    if not self.src_bn:
      return "exchange"
    cached = self._src.get(pair)
    if cached and time.time() - cached[0] < 3600:
      return cached[1]
    if not btcgate_bn_symbols():  # binance's list unreachable (startup burst, rate guard): decide later, don't cache
      return "exchange"
    src = "binance" if btcgate_bn_listed(pair) else "exchange"
    self._src[pair] = (time.time(), src)
    return src

  def btcgate_candles(self, pair: str, timeframe: str) -> DataFrame | None:
    """candles for signal maths: binance store or the bot's own data provider"""
    if self.btcgate_src(pair) == "binance":
      live = self.live
      since = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=self.BN_DAYS[timeframe]) if live else None
      out = self.btcgate_bn_read(pair, timeframe, since) if live else btcgate_bn_load(self.bn_db, pair, timeframe, since)
      return out if len(out) else None
    return self.feed.candles(pair, timeframe)

  # live store reads through the read cache (reads.py): same rows as the loaders, only the newest read each pass

  def btcgate_bn_read(self, pair: str, timeframe: str, since: pd.Timestamp) -> DataFrame:
    keep = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=self.BN_DAYS[timeframe])
    return self._reads.get(
      ("kline", self.bn_db, pair, timeframe),
      lambda start: btcgate_bn_load(self.bn_db, pair, timeframe, start),
      lambda lo, hi: btcgate_count(self.bn_db, "kline", "pair = ? and tf = ?", (pair, timeframe), lo, hi),
      since,
      keep,
    )

  def btcgate_oi_read(self, db_path: str, pair: str, since: pd.Timestamp) -> DataFrame:
    keep = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=max(self.oi_days + 1, 31) + self.BN_DAYS["5m"])
    return self._reads.get(
      ("oi", db_path, pair),
      lambda start: btcgate_oi_load(db_path, pair, start),
      lambda lo, hi: btcgate_count(db_path, "oi", "pair = ?", (pair,), lo, hi),
      since,
      keep,
    )

  def btcgate_bn_funding_read(self, pair: str) -> DataFrame | None:
    return self._reads.get(
      ("funding", self.bn_db, pair),
      lambda start: btcgate_bn_funding_load(self.bn_db, pair, start),
      lambda lo, hi: btcgate_count(self.bn_db, "funding", "pair = ?", (pair,), lo, hi),
      None,
    )

  def btcgate_oi_db(self, pair: str) -> tuple[str, str]:
    """(db, exchange) holding this pair's open interest"""
    return (self.bn_db, "binance") if self.btcgate_src(pair) == "binance" else (self.db, self.exchange)

  def btcgate_daily(self, pair: str) -> DataFrame | None:
    candles = self.btcgate_candles(pair, "1d")
    if candles is None or candles.empty:
      return None
    stamp = (candles["date"].iloc[-1], self.feeder.stamp)  # recompute on a new daily candle or new external data
    cached = self._cache.get(pair)
    if cached and cached[0] == stamp:
      return cached[1]
    daily = candles.set_index("date")[["open", "high", "low", "close", "volume"]].astype(float)
    funding = self.btcgate_funding(pair)
    if funding is not None:
      daily["funding_8h"] = btcgate_funding_per_8h(funding, daily.index, 24.0)
    external = self.feeder.btcgate_get(pair.split("/")[0])
    if external is not None:
      daily = daily.join(external.reindex(daily.index), how="left")
    labelled = btcgate_compute_all(daily, self.gate_cfg)
    result = labelled[[col for col in DAILY_COLS if col in labelled.columns]].copy()
    result["btcgate_close"] = daily["close"]
    result["btcgate_high"], result["btcgate_low"] = daily["high"], daily["low"]  # for the efficacy monitor
    result = result.reset_index()
    self._cache[pair] = (stamp, result)
    self.btcgate_log_daily(pair, result)
    return result

  def btcgate_funding(self, pair: str) -> DataFrame | None:
    """funding history, local file + live funding candles (binance source: its own funding history)"""
    if self.btcgate_src(pair) == "binance":
      return self.btcgate_bn_funding_read(pair) if self.live else btcgate_bn_funding_load(self.bn_db, pair)
    candles = self.feed.funding_candles(pair)
    sources = (self.btcgate_funding_seed(pair), self.feeder.btcgate_get_funding(pair), candles)
    frames = [src[["date", "open"]] for src in sources if src is not None and not src.empty]
    if not frames:
      return None
    funding = pd.concat(frames, ignore_index=True)
    funding = funding[funding["open"].notna()]  # live funding candles can carry NaN rows
    return funding.drop_duplicates("date", keep="last").sort_values("date")

  def btcgate_rolling(self, pair: str) -> DataFrame | None:
    """rolling 24h turbulence once per closed 1h candle, last hour logged"""
    candles = self.btcgate_candles(pair, "1h")
    if candles is None or candles.empty:
      return None
    key, stamp = ("r", pair), (candles["date"].iloc[-1], self.feeder.stamp)
    cached = self._cache.get(key)
    if cached and cached[0] == stamp:
      return cached[1]
    hourly = candles.set_index("date")[["close", "volume"]].astype(float)
    rolling = btcgate_compute_turbulence_rolling(hourly, self.btcgate_funding(pair))
    result = rolling[["btcgate_r_turb", "btcgate_r_vol_z", "btcgate_r_fund_z"]].reset_index()
    self._cache[key] = (stamp, result)
    last = rolling.iloc[-1]
    if last["btcgate_r_turb"] != -9:
      num = lambda col: None if pd.isna(last[col]) else float(last[col])  # noqa: E731
      with btcgate_db(self.db) as con:
        con.execute(
          "insert or replace into rolling values (?,?,?,?,?,?,?)",
          (
            str(rolling.index[-1]),
            pair,
            float(last["close"]),
            int(last["btcgate_r_turb"]),
            num("btcgate_r_vol_z"),
            num("btcgate_r_fund_z"),
            BTCGATE_VERSION,
          ),
        )
    return result

  def btcgate_oi_tick(self, pairs: list[str]):
    """keep open interest snapshots current, once per 5m in a background thread (live only)"""
    if not self.oi_on or not self.live:
      return
    step = pd.Timestamp.now(tz="UTC").floor("5min")
    if getattr(self, "_oi_step", None) == step or getattr(self, "_oi_busy", False):
      return
    self._oi_step, self._oi_busy = step, True

    def run():
      failed = 0
      try:
        for pair in list(pairs):
          try:
            db_path, exchange = self.btcgate_oi_db(pair)
            btcgate_oi_sync(db_path, exchange, pair, days=self.oi_days + 1, five_min_days=31 if self.forced_on else 1)
          except Exception:  # noqa: BLE001
            failed += 1
        if failed:
          log.warning(f"BTCGate fast OI: sync failed for {failed}/{len(pairs)} pairs")
      finally:
        self._oi_busy = False

    threading.Thread(target=run, daemon=True).start()

  def btcgate_oi_backtest_history(self):
    """backtests: 5m open interest for the timerange (+ the baseline window) into the store"""
    timerange = self.feed.timerange()
    start = getattr(timerange, "startdt", None) or pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=90)
    end = getattr(timerange, "stopdt", None) or pd.Timestamp.now(tz="UTC")
    start = pd.Timestamp(start).tz_convert("UTC") - pd.Timedelta(days=self.oi_days + 2)
    end = pd.Timestamp(end).tz_convert("UTC")
    pairs = [pair for pair in self.feed.config_pairs() if self.btcgate_src(pair) == "exchange"]
    added = sum(btcgate_oi_history(self.db, self.exchange, pair, start, end) for pair in pairs)
    log.info(f"BTCGate fast OI: backtest history {start:%Y-%m-%d}..{end:%Y-%m-%d}, {added} snapshots added")

  def btcgate_taker_backtest_history(self):
    """backtests: binance 5m taker volume (data.vision) for the timerange into the store"""
    timerange = self.feed.timerange()
    start = getattr(timerange, "startdt", None) or pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=90)
    end = getattr(timerange, "stopdt", None) or pd.Timestamp.now(tz="UTC")
    start, end = pd.Timestamp(start).tz_convert("UTC") - pd.Timedelta(days=10), pd.Timestamp(end).tz_convert("UTC")
    pairs = self.feed.config_pairs()
    added = sum(btcgate_taker_history(self.db, pair, start, end) for pair in pairs)
    log.info(f"BTCGate footprint: backtest taker history {start:%Y-%m-%d}..{end:%Y-%m-%d}, {added} bars")

  def btcgate_signal_5m(self, dataframe: DataFrame, pair: str) -> DataFrame:
    """5m candles on the bot's rows: the binance twin (with taker_buy) for binance-sourced pairs, else the bot's own.
    the newest binance bar is fetched on the spot if the background sync has not stored it yet"""
    if self.btcgate_src(pair) != "binance":
      return dataframe
    since = dataframe["date"].iloc[0]
    live = self.live
    bars = self.btcgate_bn_read(pair, "5m", since) if live else btcgate_bn_load(self.bn_db, pair, "5m", since)
    if live and (bars.empty or bars["date"].max() < dataframe["date"].iloc[-1]):
      try:
        btcgate_bn_sync(self.bn_db, pair, "5m", self.BN_DAYS["5m"])
        bars = self.btcgate_bn_read(pair, "5m", since)
      except Exception:  # noqa: BLE001
        pass
    sig = dataframe[["date"]].merge(bars, on="date", how="left")
    sig["volume"] = sig["volume"].fillna(0)
    return sig

  def btcgate_footprint(self, dataframe: DataFrame, pair: str, candles_15m: DataFrame, sig: DataFrame) -> None:
    """contested spikes and forced moves from binance taker volume (+ open interest for forced)"""
    if "taker_buy" in sig.columns:  # binance-sourced: the taker bars are the signal candles themselves
      taker = sig.dropna(subset=["taker_buy"])[["date", "volume", "taker_buy"]]
    else:
      live = self.live
      taker = btcgate_taker_load(self.db, pair, dataframe["date"].iloc[0] - pd.Timedelta(minutes=30))
      if live and (taker.empty or taker["date"].max() < dataframe["date"].iloc[-1]):
        try:
          btcgate_taker_sync(self.db, pair)
          taker = btcgate_taker_load(self.db, pair, dataframe["date"].iloc[0] - pd.Timedelta(minutes=30))
        except Exception:  # noqa: BLE001
          pass
    if taker.empty:
      return
    contested = btcgate_contested(sig, dataframe["btcgate_f_vol"], taker, self.fp_cut)
    dataframe["btcgate_fp_d15"] = contested["btcgate_fp_d15"].to_numpy()
    dataframe["btcgate_fp_contested"] = contested["btcgate_fp_contested"].to_numpy()
    if self.forced_on:
      since = dataframe["date"].iloc[0] - pd.Timedelta(days=31)
      db_path = self.btcgate_oi_db(pair)[0]
      open_interest = self.btcgate_oi_read(db_path, pair, since) if self.live else btcgate_oi_load(db_path, pair, since)
      forced = btcgate_forced(sig, candles_15m, taker, open_interest)
      for col in ("btcgate_forced", "btcgate_forced_z", "btcgate_forced_poi"):
        dataframe[col] = forced[col].to_numpy()

  def btcgate_risk(self, dataframe: DataFrame, pair: str):
    """chance of a big 4 h move (>= 3x the coin's usual); NaN when an input is off or missing"""
    need = ("btcgate_f_vol_z", "btcgate_dvol_6h", "btcgate_us_open")
    candles_15m = self.btcgate_candles(pair, "15m")
    if any(col not in dataframe for col in need) or candles_15m is None or candles_15m.empty:
      return np.nan
    feats = btcgate_risk_features(candles_15m)
    feats["date"] = feats["date"] + pd.Timedelta(minutes=10)  # a 15m candle's values belong to its last 5m candle
    feats["date"] = feats["date"].astype(dataframe["date"].dtype)
    aligned = pd.merge_asof(dataframe[["date"]], feats, on="date", direction="backward", tolerance=pd.Timedelta("20min"))
    return btcgate_risk_prob(aligned, dataframe["btcgate_f_vol_z"], dataframe["btcgate_dvol_6h"], dataframe["btcgate_us_open"])[
      "btcgate_risk_prob"
    ].to_numpy()

  def btcgate_fast(self, dataframe: DataFrame, pair: str) -> DataFrame:
    """fast layers on every 5m candle: 15m volume z, 1h open interest z. live: log each 15m window's max and switch-ons"""
    candles_15m = self.btcgate_candles(pair, "15m")
    sig = self.btcgate_signal_5m(dataframe, pair)  # the 5m candles the signals are measured on, same rows
    if candles_15m is None or candles_15m.empty:
      dataframe["btcgate_f_vol_z"], dataframe["btcgate_f_vol"] = np.nan, 0
    else:
      fast = btcgate_fast_volume(sig, candles_15m, self.fast_z, self.fast_days)
      dataframe["btcgate_f_vol_z"], dataframe["btcgate_f_vol"] = (
        fast["btcgate_f_vol_z"].to_numpy(),
        fast["btcgate_f_vol"].to_numpy(),
      )
    if self.oi_on:
      since = dataframe["date"].iloc[0] - pd.Timedelta(days=self.oi_days + 1)
      db_path = self.btcgate_oi_db(pair)[0]
      open_interest = self.btcgate_oi_read(db_path, pair, since) if self.live else btcgate_oi_load(db_path, pair, since)
      if len(open_interest):
        fast_oi = btcgate_fast_oi(sig, open_interest, self.oi_z, self.oi_days)
        dataframe["btcgate_f_oi_z"], dataframe["btcgate_f_oi"] = (
          fast_oi["btcgate_f_oi_z"].to_numpy(),
          fast_oi["btcgate_f_oi"].to_numpy(),
        )
        oi_change = btcgate_oi_change(sig, open_interest)
        dataframe["btcgate_oi_pct"], dataframe["btcgate_oi_ext"] = (
          oi_change["btcgate_oi_pct"].to_numpy(),
          oi_change["btcgate_oi_ext"].to_numpy(),
        )
    if self.dir_on and candles_15m is not None and not candles_15m.empty:  # catchup never fires for BTC itself
      coin_1h = self.btcgate_candles(pair, "1h")
      btc_1h = self.btcgate_candles(self.BTC, "1h")
      if coin_1h is not None and not coin_1h.empty and btc_1h is not None and not btc_1h.empty:
        fast_dir = btcgate_fast_dir(sig, dataframe["btcgate_f_vol"], coin_1h, btc_1h, crypto=not btcgate_tradfi(pair))
        for col in ("btcgate_f_dir", "btcgate_f_dir_why", "btcgate_f_warn", "btcgate_f_warn_why"):
          dataframe[col] = fast_dir[col].to_numpy()
    if self.fp_on and candles_15m is not None and not candles_15m.empty:
      self.btcgate_footprint(dataframe, pair, candles_15m, sig)
    for col, empty in (
      ("btcgate_f_oi_z", np.nan),
      ("btcgate_f_oi", 0),
      ("btcgate_f_dir", 0),
      ("btcgate_f_dir_why", ""),
      ("btcgate_f_warn", 0),
      ("btcgate_f_warn_why", ""),
      ("btcgate_fp_d15", np.nan),
      ("btcgate_fp_contested", 0),
      ("btcgate_forced", 0),
      ("btcgate_forced_z", np.nan),
      ("btcgate_forced_poi", np.nan),
    ):
      if col not in dataframe.columns:
        dataframe[col] = empty
    if not self.live or len(dataframe) < 2:
      return dataframe
    last, prev = dataframe.iloc[-1], dataframe.iloc[-2]
    num = lambda col: None if pd.isna(last[col]) else float(last[col])  # noqa: E731
    candle = last["date"]
    with btcgate_db(self.db) as con:
      con.execute(
        "insert into fast (date, pair, vol_z, vol, version, oi_z, oi) values (?,?,?,?,?,?,?)"
        " on conflict(date, pair) do update set"  # sqlite max() is NULL if either side is: coalesce both
        " vol_z = max(coalesce(vol_z, excluded.vol_z), coalesce(excluded.vol_z, vol_z)),"
        " vol = max(coalesce(vol, 0), coalesce(excluded.vol, 0)),"
        " oi_z = max(coalesce(oi_z, excluded.oi_z), coalesce(excluded.oi_z, oi_z)),"
        " oi = max(coalesce(oi, 0), coalesce(excluded.oi, 0)), version = excluded.version",
        (
          str(candle.floor("15min")),
          pair,
          num("btcgate_f_vol_z"),
          int(last["btcgate_f_vol"]),
          BTCGATE_VERSION,
          num("btcgate_f_oi_z"),
          int(last["btcgate_f_oi"]),
        ),
      )
      for layer, flag, z_col in (
        ("vol", "btcgate_f_vol", "btcgate_f_vol_z"),
        ("oi", "btcgate_f_oi", "btcgate_f_oi_z"),
      ):
        if last[flag] == 1 and prev[flag] != 1:
          con.execute(
            "insert or ignore into fast_events values (?,?,?,?,?)",
            (str(candle), pair, layer, num(z_col), BTCGATE_VERSION),
          )
          log.info(f"BTCGate fast {layer}: {pair} z {num(z_col):.1f} at {candle}")
      if last["btcgate_fp_contested"] == 1:
        con.execute(
          "insert or ignore into fast_events values (?,?,?,?,?)",
          (str(candle), pair, "fp_contested", num("btcgate_fp_d15"), BTCGATE_VERSION),
        )
        log.info(f"BTCGate footprint: {pair} contested spike (delta {num('btcgate_fp_d15'):+.3f}) at {candle}")
      if last["btcgate_forced"] != 0:
        kind = "forced_dump" if last["btcgate_forced"] < 0 else "forced_squeeze"
        con.execute(
          "insert or ignore into fast_events values (?,?,?,?,?)",
          (str(candle), pair, kind, num("btcgate_forced_z"), BTCGATE_VERSION),
        )
        log.info(f"BTCGate footprint: {pair} {kind} (z {num('btcgate_forced_z'):+.1f}) at {candle}")
        self.alerts.alert(pair, kind, float(last["close"]))
      if last["btcgate_f_dir"] != 0:
        why = last["btcgate_f_dir_why"]
        con.execute(
          "insert or ignore into fast_events values (?,?,?,?,?)",
          (str(candle), pair, f"dir_{why}", float(last["btcgate_f_dir"]), BTCGATE_VERSION),
        )
        log.info(f"BTCGate fast dir: {pair} {int(last['btcgate_f_dir']):+d} ({why}) at {candle}")
        if why in ("catchup", "catchup_base"):
          self.alerts.alert(pair, "catchup", float(last["close"]))
      if last["btcgate_f_warn"] == 1:
        why = last["btcgate_f_warn_why"]
        con.execute(
          "insert or ignore into fast_events values (?,?,?,?,?)",
          (str(candle), pair, f"warn_{why}", 1.0, BTCGATE_VERSION),
        )
        log.info(f"BTCGate fast warn: {pair} ({why}) at {candle}")
    return dataframe

  def btcgate_funding_seed(self, pair: str) -> DataFrame | None:
    """local funding history for this exchange, read once per pair"""
    if not hasattr(self, "_funding_seed"):
      self._funding_seed = {}
    if pair not in self._funding_seed:
      path = os.path.join(
        self.feed.data_dir,
        "data",
        self.feed.exchange,
        "futures",
        pair.replace("/", "_").replace(":", "_") + "-1h-funding_rate.feather",
      )
      try:
        rates = btcgate_funding_series(pd.read_feather(path))  # handles open / funding_rate / both
        self._funding_seed[pair] = pd.DataFrame({"date": rates.index, "open": rates.to_numpy()})
      except Exception:
        self._funding_seed[pair] = None
    return self._funding_seed[pair]

  def btcgate_log_daily(self, pair: str, result: DataFrame):
    last = result.iloc[-1]  # informative candles are closed ones only
    num = lambda col: None if col not in last or pd.isna(last[col]) else float(last[col])  # noqa: E731
    # until the feeder's first flow refresh a restart computes without flow: add missing rows, never replace stored ones
    verb = "insert or replace" if self.feeder.day is not None else "insert or ignore"
    with btcgate_db(self.db) as con:
      con.execute(
        f"{verb} into daily values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
          str(last["date"]),
          pair,
          num("btcgate_close"),
          num("btcgate_turb"),
          num("btcgate_vol_z"),
          num("btcgate_fund_z"),
          num("btcgate_risk_level"),
          num("btcgate_direction_score"),
          num("btcgate_direction"),
          num("btcgate_direction_n"),
          num("btcgate_trend"),
          num("btcgate_vol"),
          num("btcgate_risk"),
          num("btcgate_liq_imb"),
          num("btcgate_crowd_z"),
          num("btcgate_taker_z"),
          BTCGATE_VERSION,
        ),
      )

  BTC = "BTC/USDT:USDT"
  TEST_HOLD = timedelta(hours=24)
  TEST_COOLDOWN = timedelta(hours=4)
  TEST_ATR_MULT = 2.0
  # announcement shorts (paper test, lab overnight_0929 item 4e): short 60 min after a Binance coin delisting or a
  # monitoring tag, fixed +15 % stop, no take profit, out at 24 h. stored atr 0.075 -> barrier 2 x 0.075 = 15 %
  ANN_SHORT = {"delist": "ann_short_delist", "tag": "ann_short_tag", "okx_delist": "ann_short_okx_delist"}
  ANN_SHORT_ATR = 0.075
  # entry delay per kind: delistings 30 min (2026 perp delistings, lab delist3y/fine.out), monitoring tags 60 min
  ANN_SHORT_DELAY = {"delist": timedelta(minutes=30), "tag": timedelta(minutes=60), "okx_delist": timedelta(minutes=30)}
  TEST_RANDOM_P = 1 / 288  # ~1 random signal per pair per day

  @staticmethod
  def btcgate_asof(df: DataFrame, higher_tf: DataFrame, minutes: int, cols: list[str]) -> DataFrame:
    """attach closed higher tf values, usable from the 5m candle that closes with it"""
    shifted = higher_tf[["date"] + cols].copy()
    shifted[f"t_{minutes}_date"] = shifted["date"]
    shifted["date"] = (shifted["date"] + pd.Timedelta(minutes=minutes - 5)).astype(df["date"].dtype)  # ms vs us
    df = df.drop(columns=[col for col in cols + [f"t_{minutes}_date"] if col in df.columns])
    return pd.merge_asof(df.sort_values("date"), shifted.sort_values("date"), on="date", direction="backward")

  def btcgate_test_indicators(self, df: DataFrame, pair: str) -> DataFrame:
    df["t_rsi14"], df["t_ema12"], df["t_ema200"] = (
      ta.RSI(df, timeperiod=14),
      ta.EMA(df, timeperiod=12),
      ta.EMA(df, timeperiod=200),
    )
    candles_4h = self.feed.candles(pair, "4h")
    if candles_4h is not None and len(candles_4h) > 200:
      candles_4h = candles_4h.copy()
      candles_4h["t_up4h"] = (ta.EMA(candles_4h, timeperiod=12) > ta.EMA(candles_4h, timeperiod=200)).astype(float)
      df = self.btcgate_asof(df, candles_4h, 240, ["t_up4h"])
    candles_1h = self.feed.candles(pair, "1h")
    if candles_1h is not None and len(candles_1h) > 30:
      candles_1h = candles_1h.copy()
      candles_1h["t_close1h"] = candles_1h["close"]
      candles_1h["t_low20"] = candles_1h["low"].rolling(20).min().shift(1)  # previous 20 closed hours
      candles_1h["t_atr_pct"] = ta.ATR(candles_1h, timeperiod=14) / candles_1h["close"]
      df = self.btcgate_asof(df, candles_1h, 60, ["t_close1h", "t_low20", "t_atr_pct"])
    return df

  def btcgate_state(self, pair: str) -> tuple:
    """last daily state + rolling turbulence for a pair from the caches"""
    daily, rolling = self._cache.get(pair), self._cache.get(("r", pair))
    daily = daily[1].iloc[-1] if daily and daily[1] is not None and len(daily[1]) else None
    rolling = rolling[1].iloc[-1] if rolling and rolling[1] is not None and len(rolling[1]) else None
    num = lambda row, col: None if row is None or col not in row or pd.isna(row[col]) else float(row[col])  # noqa: E731
    return (
      num(daily, "btcgate_turb"),
      num(rolling, "btcgate_r_turb"),
      num(daily, "btcgate_trend"),
      num(daily, "btcgate_direction"),
      num(daily, "btcgate_direction_score"),
      num(daily, "btcgate_risk"),
    )

  def btcgate_test_tick(self, df: DataFrame, pair: str):
    """log this candle's signals, then score signals older than 24h"""
    need = {"t_up4h", "t_low20", "t_atr_pct", "t_60_date"}
    if len(df) < 2 or not need <= set(df.columns):
      return
    last, prev = df.iloc[-1], df.iloc[-2]
    now = last["date"].to_pydatetime()
    signals = []
    if last["t_up4h"] == 1 and last["t_rsi14"] < 45 and last["t_ema200"] < last["close"] < last["t_ema12"]:
      signals.append(("core64", 1))
    if last.get("btcgate_f_dir", 0) == 1 and last.get("btcgate_f_dir_why", "") in ("catchup", "catchup_base"):
      signals.append((f"fdir_{last['btcgate_f_dir_why']}", 1))
    if last.get("btcgate_f_warn", 0) == 1 and last.get("btcgate_f_warn_why", "") == "absorb":
      signals.append(("fwarn_absorb", -1))  # scored as down first; a warning, never a test trade
    if last["t_60_date"] != prev["t_60_date"] and last["t_close1h"] < last["t_low20"]:
      signals.append(("breakdown", -1))
    signals += self.btcgate_ann_short_signals(pair, now)
    draw = int(hashlib.md5(f"{pair}|{now}".encode()).hexdigest()[:8], 16) / 16**8  # deterministic per pair+candle
    if draw < self.TEST_RANDOM_P:
      signals.append(("random", 1 if draw < self.TEST_RANDOM_P / 2 else -1))
    rows = []
    if signals and not pd.isna(last["t_atr_pct"]):
      if self.BTC not in self._cache:
        self.btcgate_daily(self.BTC)
      if ("r", self.BTC) not in self._cache and self.roll_on:
        self.btcgate_rolling(self.BTC)
      coin_state, btc_state = self.btcgate_state(pair), self.btcgate_state(self.BTC)
      for tag, side in signals:
        last_signal = self._last_sig.get((pair, tag))
        if last_signal is not None and now - last_signal < self.TEST_COOLDOWN:
          continue
        self._last_sig[(pair, tag)] = now
        btc_turb, btc_rturb, btc_trend, btc_direction, _, btc_risk = btc_state
        rows.append(
          (
            str(now),
            pair,
            tag,
            side,
            float(last["close"]),
            self.ANN_SHORT_ATR if tag in self.ANN_SHORT.values() else float(last["t_atr_pct"]),
            *coin_state,
            btc_turb,
            btc_rturb,
            btc_trend,
            btc_direction,
            btc_risk,
            None,
            None,
            None,
            None,
            None,
            BTCGATE_VERSION,
            self.btcgate_src(pair),
          )
        )
      if rows:  # for the optional dry trade on this candle
        atr = (
          self.ANN_SHORT_ATR if any(row[2] in self.ANN_SHORT.values() for row in rows) else float(last["t_atr_pct"])
        )
        self._live_sig[pair] = (now, [(row[2], row[3]) for row in rows], atr)
    with btcgate_db(self.db) as con:
      if rows:
        con.executemany("insert or ignore into signals values (" + ",".join("?" * 24) + ")", rows)
      due = con.execute(
        "select date, tag, side, price, atr_pct from signals where pair=? and outcome is null and date<=?",
        (pair, str(now - self.TEST_HOLD)),
      ).fetchall()
      for signal_date, tag, side, price, atr in due:
        result = self.btcgate_score(
          df, pd.Timestamp(signal_date), side, price, atr, take_profit=tag not in self.ANN_SHORT.values()
        )
        if result is not None:
          con.execute(
            "update signals set outcome=?, ret=?, mfe=?, mae=?, bars=? where date=? and pair=? and tag=?",
            (*result, signal_date, pair, tag),
          )

  def btcgate_ann_short_signals(self, pair: str, now) -> list[tuple[str, int]]:
    """a short on the candle that closes at the first 5m open >= release + ANN_SHORT_DELAY of a coin delisting /
    monitoring tag for this pair's coin (announcement parse already drops futures contract removals)"""
    events = self._ann_events
    if not self.ann_on or events is None or not len(events):
      return []
    coin = re.sub(r"^1000+", "", pair.split("/")[0].upper())
    mine = events[(events["coin"] == coin) & (events["action"] == "on") & events["kind"].isin(list(self.ANN_SHORT))]
    close = pd.Timestamp(now) + timedelta(minutes=5)
    out = []
    for event in mine.itertuples(index=False):
      delay = self.ANN_SHORT_DELAY[event.kind]
      if (pd.Timestamp(event.t) + delay).ceil("5min") == close:
        out.append((self.ANN_SHORT[event.kind], -1))
        log.warning(f"BTCGate paper short: {pair} {event.kind} +{int(delay.total_seconds() // 60)} min ({event.title[:60]})")
    return out

  def btcgate_score(
    self, df: DataFrame, signal_time: pd.Timestamp, side: int, price: float, atr: float, take_profit: bool = True
  ):
    """virtual trade, +/-2 atr barriers (stop only when take_profit is False), 24h limit, None if candles missing"""
    window = df[(df["date"] > signal_time) & (df["date"] <= signal_time + self.TEST_HOLD)]
    if len(window) < int(self.TEST_HOLD / timedelta(minutes=5)) - 1:
      return None
    if side == 1:  # excursion per candle, adverse is negative
      favourable, adverse = window["high"] / price - 1, window["low"] / price - 1
    else:
      favourable, adverse = 1 - window["low"] / price, 1 - window["high"] / price
    barrier = self.TEST_ATR_MULT * atr
    hit_tp, hit_sl = (favourable >= barrier).to_numpy() & take_profit, (adverse <= -barrier).to_numpy()
    first_tp = int(np.argmax(hit_tp)) if hit_tp.any() else None
    first_sl = int(np.argmax(hit_sl)) if hit_sl.any() else None
    if first_sl is not None and (first_tp is None or first_sl <= first_tp):
      outcome, ret, bars = "sl", -barrier, first_sl + 1
    elif first_tp is not None:
      outcome, ret, bars = "tp", barrier, first_tp + 1
    else:
      outcome, ret, bars = "time", side * (window["close"].iloc[-1] / price - 1), len(window)
    return outcome, float(ret), float(favourable.iloc[:bars].max()), float(adverse.iloc[:bars].min()), bars
