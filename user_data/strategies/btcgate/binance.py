"""binance usd-m public data as the signal source ("measure on binance, trade anywhere"): candles with taker buy volume,
funding and open interest, kept in their own sqlite file. no account or key. bybit pairs are matched to their binance
twin; pairs binance does not list fall back to the bot's own exchange"""

from __future__ import annotations

import io
import time
import urllib.error
import urllib.request
import zipfile

import pandas as pd

from .oi import btcgate_oi_get
from .db import btcgate_db

FAPI = "https://fapi.binance.com"
TF_MINUTES = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}
VISION_M = "https://data.binance.vision/data/futures/um/monthly/klines/{sym}/{tf}/{sym}-{tf}-{month}.zip"
VISION_D = "https://data.binance.vision/data/futures/um/daily/klines/{sym}/{tf}/{sym}-{tf}-{day}.zip"
RENAME = {"SHIB1000": "1000SHIB"}  # bybit base -> binance base where they differ
_SYMBOLS: dict = {"at": 0.0, "set": set()}
_TRADFI: dict = {"at": 0.0, "set": set()}


def btcgate_bn_symbol(pair: str) -> str:
  """freqtrade pair -> binance usd-m symbol, 'SHIB1000/USDT:USDT' -> '1000SHIBUSDT'"""
  base, quote = pair.split(":")[0].split("/")
  return f"{RENAME.get(base, base)}{quote}"


def btcgate_bn_symbols(max_age: float = 6 * 3600) -> set[str]:
  """binance usd-m perpetuals trading now (cached a few hours). empty set if the api is unreachable"""
  if time.time() - _SYMBOLS["at"] > max_age or not _SYMBOLS["set"]:
    info = btcgate_oi_get(f"{FAPI}/fapi/v1/exchangeInfo")
    if info and info.get("symbols"):
      _SYMBOLS["set"] = {
        symbol["symbol"]
        for symbol in info["symbols"]
        if symbol.get("contractType") == "PERPETUAL" and symbol.get("status") == "TRADING"
      }
      _SYMBOLS["at"] = time.time()
  return _SYMBOLS["set"]


def btcgate_tradfi_bases(max_age: float = 6 * 3600) -> set[str]:
  """bases of stock, etf, commodity and fx perps (binance underlyingType not COIN, bybit symbolType stock / ETF /
  commodity / forex), cached a few hours. the crypto-only rules skip them"""
  if time.time() - _TRADFI["at"] > max_age or not _TRADFI["set"]:
    found = set()
    info = btcgate_oi_get(f"{FAPI}/fapi/v1/exchangeInfo")
    for symbol in (info or {}).get("symbols") or []:
      if symbol.get("underlyingType") not in (None, "COIN"):
        found.add(symbol.get("baseAsset", ""))
    bybit = btcgate_oi_get("https://api.bybit.com/v5/market/instruments-info?category=linear&limit=1000")
    for symbol in ((bybit or {}).get("result") or {}).get("list") or []:
      if symbol.get("symbolType") in ("stock", "ETF", "commodity", "forex"):
        found.add(symbol.get("baseCoin", ""))
    found.discard("")
    if found:
      _TRADFI.update(set=found, at=time.time())
  return _TRADFI["set"]


def btcgate_tradfi(pair: str) -> bool:
  return pair.split("/")[0] in btcgate_tradfi_bases()


def btcgate_bn_listed(pair: str) -> bool:
  symbols = btcgate_bn_symbols()
  return btcgate_bn_symbol(pair) in symbols if symbols else False


def btcgate_bn_frame(rows: list) -> pd.DataFrame:
  """binance kline rows -> date (open), open, high, low, close, volume, taker_buy"""
  out = pd.DataFrame(
    [
      (int(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5]), float(row[9]))
      for row in rows
    ],
    columns=["ts", "open", "high", "low", "close", "volume", "taker_buy"],
  ).drop_duplicates("ts")
  out["date"] = pd.to_datetime(out["ts"], unit="ms", utc=True)
  return (
    out[["date", "open", "high", "low", "close", "volume", "taker_buy"]].sort_values("date").reset_index(drop=True)
  )


def btcgate_bn_store(db_path: str, pair: str, tf: str, bars: pd.DataFrame) -> int:
  with btcgate_db(db_path) as con:
    con.execute(
      "create table if not exists kline (pair text, tf text, date text, open real, high real, low real, close real,"
      " volume real, taker_buy real, primary key (pair, tf, date))"
    )
    before = con.total_changes
    con.executemany(
      "insert or replace into kline values (?,?,?,?,?,?,?,?,?)",
      [
        (pair, tf, str(bar.date), bar.open, bar.high, bar.low, bar.close, bar.volume, bar.taker_buy)
        for bar in bars.itertuples()
      ],
    )
    return con.total_changes - before


def btcgate_bn_load(db_path: str, pair: str, tf: str, since: pd.Timestamp | None = None) -> pd.DataFrame:
  """stored closed candles, freqtrade layout plus taker_buy"""
  cols = ["date", "open", "high", "low", "close", "volume", "taker_buy"]
  try:
    with btcgate_db(db_path) as con:
      query = "select " + ", ".join(cols) + " from kline where pair = ? and tf = ?"
      args: tuple = (pair, tf)
      if since is not None:
        query, args = query + " and date >= ?", (pair, tf, str(since))
      out = pd.read_sql(query, con, params=args)
  except Exception:  # noqa: BLE001  no table yet
    out = pd.DataFrame(columns=cols)
  out["date"] = pd.to_datetime(out["date"], utc=True, format="ISO8601")
  return out.sort_values("date").reset_index(drop=True)


def btcgate_bn_fetch(pair: str, tf: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
  """closed candles in [start, end] from the api, 1500 per request"""
  step = pd.Timedelta(minutes=TF_MINUTES[tf])
  sym, rows, cursor = btcgate_bn_symbol(pair), [], start
  while cursor <= end:
    need = int((end - cursor) / step) + 2  # a small limit costs less request weight (1 for < 100 candles)
    url = (
      f"{FAPI}/fapi/v1/klines?symbol={sym}&interval={tf}&limit={min(1500, max(need, 1))}"
      f"&startTime={int(cursor.value // 10**6)}&endTime={int(end.value // 10**6)}"
    )
    page = btcgate_oi_get(url)
    if not page or not isinstance(page, list):
      break
    rows += page
    last = pd.Timestamp(int(page[-1][0]), unit="ms", tz="UTC")
    if len(page) < min(1500, max(need, 1)):
      break
    cursor = last + step
    time.sleep(0.1)
  if not rows:
    return btcgate_bn_frame([])
  bars = btcgate_bn_frame(rows)
  return bars[bars["date"] + step <= pd.Timestamp.now(tz="UTC")]  # the forming candle is never stored


def btcgate_bn_sync(db_path: str, pair: str, tf: str, days: float, now: pd.Timestamp | None = None) -> int:
  """keep `days` of closed candles current: from the last stored one (overlap 2) or the full window"""
  now = now or pd.Timestamp.now(tz="UTC")
  step = pd.Timedelta(minutes=TF_MINUTES[tf])
  since = now - pd.Timedelta(days=days)
  try:  # count and newest only: loading the whole window every 5m step was most of the worker's cpu
    with btcgate_db(db_path) as con:
      have, newest = con.execute(
        "select count(*), max(date) from kline where pair = ? and tf = ? and date >= ?", (pair, tf, str(since))
      ).fetchone()
  except Exception:  # noqa: BLE001  no table yet
    have, newest = 0, None
  full = have >= (pd.Timedelta(days=days) / step) * 0.95
  start = pd.Timestamp(newest) - 2 * step if full else since
  return btcgate_bn_store(db_path, pair, tf, btcgate_bn_fetch(pair, tf, start, now))


def btcgate_bn_history(db_path: str, pair: str, tf: str, start: pd.Timestamp, end: pd.Timestamp) -> int:
  """backtests: data.vision monthly archives (daily for the current month)"""
  sym = btcgate_bn_symbol(pair)
  this_month = pd.Timestamp.now(tz="UTC").tz_convert(None).to_period("M")
  urls = [
    VISION_M.format(sym=sym, tf=tf, month=str(month))
    for month in pd.period_range(start.tz_convert(None), end.tz_convert(None), freq="M")
    if month < this_month
  ]
  month_start = this_month.to_timestamp().tz_localize("UTC")
  if end >= month_start:
    urls += [
      VISION_D.format(sym=sym, tf=tf, day=f"{day:%Y-%m-%d}") for day in pd.date_range(month_start, end.normalize())
    ]
  frames = []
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
    frames.append(btcgate_bn_frame(table.to_numpy().tolist()))
  if not frames:
    return 0
  bars = pd.concat(frames).drop_duplicates("date")
  return btcgate_bn_store(db_path, pair, tf, bars[(bars["date"] >= start) & (bars["date"] <= end)])


def btcgate_bn_funding_sync(
  db_path: str, pair: str, days: int = 800, now: pd.Timestamp | None = None, start: pd.Timestamp | None = None
) -> int:
  """funding rate history (every settlement) into table funding, from `start` (or `days` back) on the first run,
  then from the last stored one. 1000 per request"""
  now = now or pd.Timestamp.now(tz="UTC")
  with btcgate_db(db_path) as con:
    con.execute("create table if not exists funding (pair text, date text, rate real, primary key (pair, date))")
    last = con.execute("select max(date) from funding where pair = ?", (pair,)).fetchone()[0]
  first = start if start is not None else now - pd.Timedelta(days=days)
  cursor = pd.Timestamp(last) + pd.Timedelta(seconds=1) if last and pd.Timestamp(last) >= first else first
  rows, sym = [], btcgate_bn_symbol(pair)
  while cursor < now:
    page = btcgate_oi_get(
      f"{FAPI}/fapi/v1/fundingRate?symbol={sym}&limit=1000&startTime={int(cursor.value // 10**6)}"
      f"&endTime={int(now.value // 10**6)}"
    )
    if not page or not isinstance(page, list):
      break
    rows += [
      (pair, str(pd.Timestamp(int(record["fundingTime"]), unit="ms", tz="UTC")), float(record["fundingRate"]))
      for record in page
    ]
    if len(page) < 1000:
      break
    cursor = pd.Timestamp(int(page[-1]["fundingTime"]) + 1, unit="ms", tz="UTC")
    time.sleep(0.1)
  with btcgate_db(db_path) as con:
    before = con.total_changes
    con.executemany("insert or ignore into funding values (?,?,?)", rows)
    return con.total_changes - before


def btcgate_bn_funding_load(db_path: str, pair: str, since: pd.Timestamp | None = None) -> pd.DataFrame | None:
  """funding in the layout the turbulence code expects: date, open (= rate)"""
  try:
    with btcgate_db(db_path) as con:
      if since is None:
        out = pd.read_sql("select date, rate as open from funding where pair = ? order by date", con, params=(pair,))
      else:
        out = pd.read_sql(
          "select date, rate as open from funding where pair = ? and date >= ? order by date", con,
          params=(pair, str(since)),
        )
  except Exception:  # noqa: BLE001
    return None
  if out.empty:
    return None
  out["date"] = pd.to_datetime(out["date"], utc=True, format="ISO8601")
  return out
