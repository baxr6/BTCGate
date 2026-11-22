"""order flow (footprint) layers from 5m taker buy volume. two validated uses, both about the move, not its direction:
contested: a fast volume spike with both sides trading heavily (|delta| <= 0.076) is followed by a bigger 4h move
  (x1.2-1.3 big-move rate, confirmed on 141 unseen coins).
forced: a big aggressive 15m move made while open interest drains (positions forced out) reverts more than the same
  move with positions opening (+8.8 bp over 60 min, 2023-26; same sign 2021-22 and 2026 holdout). use it to avoid
  shorting into a forced dump or chasing a squeeze.
taker volume comes from binance usd-m candles (bybit candles have no taker split), live api or data.vision archive"""

from __future__ import annotations

import io
import time
import urllib.error
import urllib.request
import zipfile

import numpy as np
import pandas as pd

from .oi import btcgate_oi_get, btcgate_oi_symbol
from .db import btcgate_db

FAPI_KLINES = "https://fapi.binance.com/fapi/v1/klines?symbol={sym}&interval=5m&limit={limit}"
VISION_KLINES_M = "https://data.binance.vision/data/futures/um/monthly/klines/{sym}/5m/{sym}-5m-{month}.zip"
VISION_KLINES_D = "https://data.binance.vision/data/futures/um/daily/klines/{sym}/5m/{sym}-5m-{day}.zip"
CONTESTED_CUT = 0.0764  # bottom third of |delta| at spikes, 2021-23 only
FORCED_Z, FORCED_POI, FORCED_IMB = 3.0, 0.05, 0.15


def btcgate_taker_store(db_path: str, pair: str, bars: pd.DataFrame) -> int:
  """closed 5m bars (date, volume, taker_buy) into table taker, newer copies replace older ones"""
  with btcgate_db(db_path) as con:
    con.execute(
      "create table if not exists taker (pair text, date text, volume real, taker_buy real, primary key (pair, date))"
    )
    before = con.total_changes
    con.executemany(
      "insert or replace into taker values (?,?,?,?)",
      [(pair, str(bar.date), float(bar.volume), float(bar.taker_buy)) for bar in bars.itertuples()],
    )
    return con.total_changes - before


def btcgate_taker_load(db_path: str, pair: str, since: pd.Timestamp | None = None) -> pd.DataFrame:
  try:
    with btcgate_db(db_path) as con:
      query = "select date, volume, taker_buy from taker where pair = ?" + (
        " and date >= ?" if since is not None else ""
      )
      out = pd.read_sql(query, con, params=(pair, str(since)) if since is not None else (pair,))
  except Exception:  # noqa: BLE001  no table yet
    out = pd.DataFrame({"date": [], "volume": [], "taker_buy": []})
  out["date"] = pd.to_datetime(out["date"], utc=True, format="ISO8601")
  return out.sort_values("date").reset_index(drop=True)


def btcgate_taker_rows(rows: list) -> pd.DataFrame:
  """binance kline rows -> date (open), volume, taker_buy"""
  out = pd.DataFrame(
    [(int(row[0]), float(row[5]), float(row[9])) for row in rows], columns=["ts", "volume", "taker_buy"]
  ).drop_duplicates("ts")
  out["date"] = pd.to_datetime(out["ts"], unit="ms", utc=True)
  return out[["date", "volume", "taker_buy"]].sort_values("date").reset_index(drop=True)


def btcgate_taker_sync(db_path: str, pair: str, limit: int = 12, now: pd.Timestamp | None = None) -> int:
  """live: the last `limit` CLOSED 5m bars from the binance api (no key). returns rows written"""
  now = now or pd.Timestamp.now(tz="UTC")
  rows = btcgate_oi_get(FAPI_KLINES.format(sym=btcgate_oi_symbol(pair), limit=limit + 1))
  if not rows or not isinstance(rows, list):
    return 0
  bars = btcgate_taker_rows(rows)
  bars = bars[bars["date"] + pd.Timedelta(minutes=5) <= now]  # the forming bar is not stored
  return btcgate_taker_store(db_path, pair, bars)


def btcgate_taker_history(db_path: str, pair: str, start: pd.Timestamp, end: pd.Timestamp) -> int:
  """backtests: data.vision monthly archives (daily for the current month) into the store"""
  sym, frames = btcgate_oi_symbol(pair), []
  this_month = pd.Timestamp.now(tz="UTC").tz_convert(None).to_period("M")
  urls = [
    VISION_KLINES_M.format(sym=sym, month=str(month))
    for month in pd.period_range(start.tz_convert(None), end.tz_convert(None), freq="M")
    if month < this_month
  ]
  month_start = this_month.to_timestamp().tz_localize("UTC")
  if end >= month_start:
    urls += [
      VISION_KLINES_D.format(sym=sym, day=f"{day:%Y-%m-%d}") for day in pd.date_range(month_start, end.normalize())
    ]
  for url in urls:
    raw = None
    for attempt in range(3):
      try:
        with urllib.request.urlopen(url, timeout=60) as response:
          raw = response.read()
        break
      except urllib.error.HTTPError as e:
        if e.code == 404:
          break
        time.sleep(2 * (attempt + 1))
      except Exception:  # noqa: BLE001
        time.sleep(2 * (attempt + 1))
    if raw is None:
      continue
    archive = zipfile.ZipFile(io.BytesIO(raw))
    text = archive.read(archive.namelist()[0]).decode()
    table = pd.read_csv(io.StringIO(text), header=0 if text.startswith("open_time") else None)
    frames.append(btcgate_taker_rows(table.to_numpy().tolist()))
  if not frames:
    return 0
  bars = pd.concat(frames)
  return btcgate_taker_store(db_path, pair, bars[(bars["date"] >= start) & (bars["date"] <= end)])


def btcgate_fp_delta(candles_5m: pd.DataFrame, taker: pd.DataFrame, bars: int = 3) -> np.ndarray:
  """(2 * taker buys - volume) / volume over the last `bars` 5m candles ending at each candle, nan without data"""
  by_date = taker.set_index("date")
  dates = pd.DatetimeIndex(pd.to_datetime(candles_5m["date"], utc=True))
  grid = pd.date_range(dates.min(), dates.max(), freq="5min") if len(dates) else dates
  buy = by_date["taker_buy"].reindex(grid)
  vol = by_date["volume"].reindex(grid)
  buy_sum, vol_sum = buy.rolling(bars, min_periods=bars).sum(), vol.rolling(bars, min_periods=bars).sum()
  return ((2 * buy_sum - vol_sum) / vol_sum.where(vol_sum > 0)).reindex(dates).to_numpy()


def btcgate_contested(
  candles_5m: pd.DataFrame,
  vol_flag: pd.Series,
  taker: pd.DataFrame,
  cut: float = CONTESTED_CUT,
  prefix: str = "btcgate_",
) -> pd.DataFrame:
  """fp_d15 = taker imbalance of the last 15 minutes (raw, every candle). fp_contested = 1 on the first fast volume
  switch-on in 24 h when |fp_d15| <= cut: both sides heavy, a bigger move is more likely (size, not direction)"""
  frame = candles_5m[["date"]].copy()
  frame["flag"] = np.asarray(vol_flag, dtype=float)
  d15 = btcgate_fp_delta(candles_5m, taker, 3)
  switch = (frame["flag"] == 1) & (frame["flag"].shift(1) == 0)
  recent = switch.astype(int).shift(1).rolling(288, min_periods=1).max() == 1
  contested = switch & ~recent & (np.abs(d15) <= cut)
  return pd.DataFrame(
    {prefix + "fp_d15": d15, prefix + "fp_contested": contested.to_numpy().astype("int8")}, index=candles_5m.index
  )


def btcgate_forced(
  candles_5m: pd.DataFrame,
  candles_15m: pd.DataFrame,
  taker: pd.DataFrame,
  oi: pd.DataFrame,
  days: int = 30,
  prefix: str = "btcgate_",
) -> pd.DataFrame:
  """forced = -1 (forced dump) / +1 (forced squeeze) / 0: the last 15 minutes moved >= 3 sigma (vs 15m returns of the
  previous `days`), taker flow pushed it (same sign, |imbalance| >= 0.15) and open interest DRAINED (its 15m change in
  the bottom 5 % of the previous `days`). at most one per 60 minutes. forced_z / forced_poi are the raw inputs"""
  dates = pd.DatetimeIndex(pd.to_datetime(candles_5m["date"], utc=True))
  candles = candles_5m.set_index(dates)
  r_w = np.log(candles["close"]) - np.log(candles["open"].shift(2))
  c15 = candles_15m.set_index(pd.DatetimeIndex(pd.to_datetime(candles_15m["date"], utc=True))).sort_index()
  r15 = np.log(c15["close"]).diff()
  window_15m = days * 96
  sigma15 = r15.rolling(window_15m, min_periods=window_15m // 2).std()
  # a 15m candle's sigma is usable once it has closed: 15m open + 15 min <= the 5m candle's close
  sig = sigma15.reindex(dates + pd.Timedelta(minutes=5) - pd.Timedelta(minutes=15), method="ffill").to_numpy()
  move_z = r_w.to_numpy() / sig
  if len(oi):
    snaps = oi.set_index(pd.DatetimeIndex(pd.to_datetime(oi["date"], utc=True)))["open_interest"].astype(float)
    snaps = np.log(snaps[~snaps.index.duplicated(keep="last")].sort_index().replace(0, np.nan))
    grid = snaps.reindex(
      pd.date_range(snaps.index.min().floor("5min"), dates.max() + pd.Timedelta(minutes=5), freq="5min"),
      method="ffill",
      tolerance=pd.Timedelta(minutes=10),
    )
    change = grid - grid.shift(3)  # 15m change at every 5m step
    window_5m = days * 288
    pct = change.rolling(window_5m, min_periods=window_5m // 2).rank(pct=True)
    poi = pct.reindex(dates + pd.Timedelta(minutes=5)).to_numpy()  # snapshots known by the candle's close
  else:
    poi = np.full(len(dates), np.nan)
  imb = btcgate_fp_delta(candles_5m, taker, 3)
  hit = (
    (np.abs(move_z) >= FORCED_Z)
    & (poi <= FORCED_POI)
    & (np.sign(imb) == np.sign(r_w.to_numpy()))
    & (np.abs(imb) >= FORCED_IMB)
  )
  forced = np.zeros(len(dates), dtype="int8")
  last = -(10**9)
  for i in np.flatnonzero(np.nan_to_num(hit, nan=0).astype(bool)):
    if i - last >= 12:  # one per 60 minutes
      forced[i] = int(np.sign(r_w.iloc[i]))
      last = i
  return pd.DataFrame(
    {prefix + "forced": forced, prefix + "forced_z": move_z, prefix + "forced_poi": poi}, index=candles_5m.index
  )
