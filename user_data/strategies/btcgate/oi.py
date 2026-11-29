"""open interest snapshots: bybit / binance public apis live, binance data.vision archive for history, sqlite store

one row per (pair, snapshot time), open interest in base units. the fast OI layer (fast.py) needs the last hour of 5m
snapshots plus on-the-hour snapshots for its 30 day baseline, so a fresh start fetches ~31 days of 1h + a day of 5m.
"""

from __future__ import annotations

import io
import json
import re
import threading
import time
import urllib.error
import urllib.request
import zipfile

import pandas as pd
from .db import btcgate_db

BYBIT_OI = (
  "https://api.bybit.com/v5/market/open-interest?category=linear&symbol={sym}&intervalTime={interval}&limit=200"
)
BINANCE_OI = "https://fapi.binance.com/futures/data/openInterestHist?symbol={sym}&period={interval}&limit=500"
VISION_METRICS = "https://data.binance.vision/data/futures/um/daily/metrics/{sym}/{sym}-metrics-{day}.zip"
INTERVALS = {"bybit": {"5m": "5min", "1h": "1h"}, "binance": {"5m": "5m", "1h": "1h"}}
STEP_MS = {"5m": 300_000, "1h": 3_600_000}


# binance rate guard, shared by every binance call in this process. binance allows 2400 request weight a minute per
# IP and answers 429 then 418 (an IP ban) when it is exceeded; retrying during a ban lengthens it
BINANCE_HOSTS = ("fapi.binance.com", "api.binance.com")
BINANCE_WEIGHT_PER_MIN = 900  # this process's share, several bots can run on one IP
_BINANCE = {"blocked_until": 0.0, "window": []}
_BINANCE_LOCK = threading.Lock()


def btcgate_binance_weight(url: str) -> int:
  """request weight of a binance futures call (klines scale with the limit)"""
  limit = re.search(r"[?&]limit=(\d+)", url)
  requested = int(limit.group(1)) if limit else 500
  if "/klines" in url:
    return 1 if requested < 100 else 2 if requested < 500 else 5 if requested <= 1000 else 10
  return 5 if "exchangeInfo" not in url else 1


def btcgate_binance_wait(url: str) -> bool:
  """block until the call fits in the per-minute budget; False while binance has this IP banned"""
  weight = btcgate_binance_weight(url)
  while True:
    with _BINANCE_LOCK:
      now = time.time()
      if now < _BINANCE["blocked_until"]:
        return False
      _BINANCE["window"] = [(stamp, cost) for stamp, cost in _BINANCE["window"] if now - stamp < 60]
      if sum(cost for _, cost in _BINANCE["window"]) + weight <= BINANCE_WEIGHT_PER_MIN:
        _BINANCE["window"].append((now, weight))
        return True
    time.sleep(0.5)


def btcgate_binance_block(error: urllib.error.HTTPError) -> None:
  """after a 418 / 429 stop all binance calls until binance says, at least 2 minutes"""
  body = ""
  try:
    body = error.read().decode("utf-8", "replace")
  except Exception:  # noqa: BLE001
    pass
  until = time.time() + 120
  banned = re.search(r"banned until (\d{13})", body)
  if banned:
    until = max(until, int(banned.group(1)) / 1000 + 5)
  retry = error.headers.get("Retry-After") if error.headers else None
  if retry and str(retry).isdigit():
    until = max(until, time.time() + int(retry) + 1)
  with _BINANCE_LOCK:
    _BINANCE["blocked_until"] = max(_BINANCE["blocked_until"], until)


def btcgate_oi_get(url: str, timeout: int = 20):
  """json from a public api, None on failure. binance calls respect the shared rate guard and never retry into a ban"""
  binance = any(host in url for host in BINANCE_HOSTS)
  for attempt in range(4):
    if binance and not btcgate_binance_wait(url):
      return None
    try:
      # own user agent: okx refuses python's default one (403)
      request = urllib.request.Request(url, headers={"User-Agent": "btcgate"})
      with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())
    except urllib.error.HTTPError as e:
      if e.code in (400, 404):
        return None
      if binance and e.code in (418, 429):
        btcgate_binance_block(e)
        return None
      time.sleep(2 * (attempt + 1))
    except Exception:  # noqa: BLE001
      time.sleep(2 * (attempt + 1))
  return None


def btcgate_oi_symbol(pair: str) -> str:
  """freqtrade pair -> exchange symbol, SOL/USDT:USDT -> SOLUSDT"""
  base, quote = pair.split(":")[0].split("/")
  return base + quote


def btcgate_oi_fetch(exchange: str, pair: str, interval: str, start_ms: int, end_ms: int) -> pd.DataFrame:
  """snapshots in [start_ms, end_ms] from the exchange api, oldest first (binance keeps only the last 30 days)"""
  sym, step = btcgate_oi_symbol(pair), STEP_MS[interval]
  if exchange == "binance":  # the api refuses anything older than 30 days
    start_ms = max(start_ms, end_ms - 30 * 86_400_000 + step)
  base = (BYBIT_OI if exchange == "bybit" else BINANCE_OI).format(sym=sym, interval=INTERVALS[exchange][interval])
  page = 200 if exchange == "bybit" else 500
  rows, cursor_end = [], end_ms
  while cursor_end >= start_ms:
    window_start = max(start_ms, cursor_end - (page - 1) * step)
    data = btcgate_oi_get(f"{base}&startTime={window_start}&endTime={cursor_end}")
    items = (data or {}).get("result", {}).get("list", []) if exchange == "bybit" else (data or [])
    if not items:
      break
    for item in items:
      value = item["openInterest"] if exchange == "bybit" else item["sumOpenInterest"]
      rows.append((int(item["timestamp"]), float(value)))
    oldest = min(int(item["timestamp"]) for item in items)
    if oldest <= start_ms:
      break
    cursor_end = oldest - step
  return btcgate_oi_frame(rows)


def btcgate_oi_frame(rows) -> pd.DataFrame:
  out = pd.DataFrame(rows, columns=["ts", "open_interest"])
  out["date"] = pd.to_datetime(out["ts"], unit="ms", utc=True)
  return out[["date", "open_interest"]].drop_duplicates("date").sort_values("date").reset_index(drop=True)


def btcgate_oi_vision(pair: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
  """binance history from the data.vision daily metrics (5m sum_open_interest), for backtests"""
  sym, rows = btcgate_oi_symbol(pair), []
  for day in pd.date_range(start.normalize(), end.normalize(), freq="D"):
    raw = None
    for attempt in range(3):
      try:
        with urllib.request.urlopen(VISION_METRICS.format(sym=sym, day=f"{day:%Y-%m-%d}"), timeout=60) as response:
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
    day_rows = pd.read_csv(archive.open(archive.namelist()[0]), usecols=["create_time", "sum_open_interest"])
    # the archive stamps a snapshot 5 minutes before the api does (checked: +5m matches exactly), use the api time
    stamps = pd.to_datetime(day_rows["create_time"], utc=True).dt.as_unit("ms").astype("int64") + 300_000
    rows += list(zip(stamps.tolist(), day_rows["sum_open_interest"].astype(float).tolist(), strict=True))
  return btcgate_oi_frame(rows)


def btcgate_oi_store(db_path: str, pair: str, oi: pd.DataFrame) -> int:
  """add snapshots to table oi (kept), existing rows untouched. returns rows added"""
  if oi is None or oi.empty:
    return 0
  with btcgate_db(db_path) as con:
    con.execute("create table if not exists oi (date text, pair text, open_interest real, primary key (date, pair))")
    # loads ask by pair: the date-first key scans every coin's rows (an older store gets it on its next sync)
    con.execute("create index if not exists oi_pair_date on oi (pair, date)")
    before = con.total_changes
    con.executemany(
      "insert or ignore into oi values (?,?,?)",
      [(str(date), pair, float(value)) for date, value in zip(oi["date"], oi["open_interest"], strict=True)],
    )
    return con.total_changes - before


def btcgate_oi_load(db_path: str, pair: str, since: pd.Timestamp | None = None) -> pd.DataFrame:
  try:
    with btcgate_db(db_path) as con:
      query = "select date, open_interest from oi where pair = ?" + (" and date >= ?" if since is not None else "")
      out = pd.read_sql(query, con, params=(pair, str(since)) if since is not None else (pair,))
  except Exception:  # noqa: BLE001  no table yet
    out = pd.DataFrame({"date": [], "open_interest": []})
  out["date"] = pd.to_datetime(out["date"], utc=True, format="ISO8601")
  return out.sort_values("date").reset_index(drop=True)


def btcgate_oi_sync(
  db_path: str, exchange: str, pair: str, days: int = 31, now: pd.Timestamp | None = None, five_min_days: int = 1
) -> int:
  """keep the store current for one pair: 1h snapshots for the baseline, 5m for the last `five_min_days`"""
  now = now or pd.Timestamp.now(tz="UTC")
  have = btcgate_oi_load(db_path, pair, now - pd.Timedelta(days=max(days, five_min_days)))
  end_ms = int(now.value // 10**6)
  hourly = have[(have["date"].dt.minute == 0) & (have["date"] >= now - pd.Timedelta(days=days))]
  start_1h = hourly["date"].max() if len(hourly) >= days * 24 * 0.9 else now - pd.Timedelta(days=days)
  added = btcgate_oi_store(db_path, pair, btcgate_oi_fetch(exchange, pair, "1h", int(start_1h.value // 10**6), end_ms))
  recent = have[(have["date"] >= now - pd.Timedelta(days=five_min_days)) & (have["date"].dt.minute != 0)]
  full = len(recent) >= five_min_days * 264 * 0.9  # 264 non-hour 5m snapshots a day
  start_5m = recent["date"].max() if full else now - pd.Timedelta(days=five_min_days)
  added += btcgate_oi_store(
    db_path, pair, btcgate_oi_fetch(exchange, pair, "5m", int(start_5m.value // 10**6), end_ms)
  )
  return added


def btcgate_oi_history(db_path: str, exchange: str, pair: str, start: pd.Timestamp, end: pd.Timestamp) -> int:
  """backtests: 5m snapshots for [start, end] into the store (bybit api, binance data.vision archive)"""
  if exchange == "binance":
    return btcgate_oi_store(db_path, pair, btcgate_oi_vision(pair, start, end))
  return btcgate_oi_store(
    db_path, pair, btcgate_oi_fetch(exchange, pair, "5m", int(start.value // 10**6), int(end.value // 10**6))
  )
