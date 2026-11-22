"""big token unlocks (cliff unlocks >= 5 % of the unlocked supply) from defillama's public emission files, known weeks
ahead. coins lagged btc by about 5 % in the week before to the day after (2026 + unseen coins), about 1.5 % otherwise"""

from __future__ import annotations

import re
import time

import numpy as np
import pandas as pd

from .announcements import btcgate_ann_get
from .db import btcgate_db

LLAMA_UNLOCK_LIST = "https://defillama-datasets.llama.fi/emissionsProtocolsList"
LLAMA_UNLOCK_ONE = "https://defillama-datasets.llama.fi/emissions/{slug}"
LLAMA_PROTOCOLS = "https://api.llama.fi/protocols"
COINGECKO_LIST = "https://api.coingecko.com/api/v3/coins/list"
UNLOCK_SKIP = {
  "BTC",
  "ETH",
  "BNB",
  "WBTC",
  "WETH",
  "USDT",
  "USDC",
  "BUSD",
  "DAI",
  "TUSD",
  "USDP",
  "FDUSD",
  "UST",
  "USTC",
  "USDD",
  "PYUSD",
  "USDE",
  "FRAX",
  "-",
  "",
}
UNLOCK_REFRESH_SECS = 86400


def btcgate_unlock_parse(
  files: list[dict], protocol_symbols: dict[str, str], gecko_symbols: dict[str, str]
) -> pd.DataFrame:
  """emission files -> cliff unlocks per coin and day, size = tokens / unlocked supply at the last point before the day"""
  rows = []
  for emission in files:
    ids = emission.get("defillamaIds") or emission.get("ids") or []
    coin = next(
      (
        protocol_symbols[str(protocol_id)]
        for protocol_id in ids
        if protocol_symbols.get(str(protocol_id)) not in (None, "", "-")
      ),
      "",
    )
    coin = coin or gecko_symbols.get(emission.get("gecko_id") or "", "")
    supply = emission.get("supply")
    if supply is None:  # raw defillama file: sum every section's unlocked amount per timestamp
      total: dict[int, float] = {}
      for section in (emission.get("documentedData") or {}).get("data") or []:
        for point in section["data"]:
          total[point["timestamp"]] = total.get(point["timestamp"], 0.0) + (point.get("unlocked") or 0)
      supply = sorted(total.items())
    events = emission.get("events") if "events" in emission else (emission.get("metadata") or {}).get("events")
    if coin in UNLOCK_SKIP or not events or not supply:
      continue
    supply_times = np.array([sample[0] for sample in supply], dtype=np.int64)
    supply_values = np.array([sample[1] for sample in supply], dtype=float)
    by_day: dict[pd.Timestamp, float] = {}
    for event in events:
      if event.get("unlockType") != "cliff" or not event.get("timestamp"):
        continue
      day = pd.Timestamp(int(event["timestamp"]), unit="s", tz="UTC").normalize()
      by_day[day] = by_day.get(day, 0.0) + float(sum(amount or 0 for amount in event.get("noOfTokens") or []))
    for day, tokens in by_day.items():
      last_point = np.searchsorted(supply_times, int(day.timestamp()), side="left") - 1
      if (
        last_point >= 0 and supply_values[last_point] > 0 and tokens > 0 and tokens / supply_values[last_point] >= 0.01
      ):
        rows.append((coin, day, tokens / supply_values[last_point], emission.get("slug", "")))
  out = pd.DataFrame(rows, columns=["coin", "day", "size", "slug"])
  return out.sort_values(["day", "coin"], kind="stable").reset_index(drop=True)


def btcgate_unlock_slim(d: dict, slug: str) -> dict:
  """raw emission file -> ids, gecko id, cliff events and the unlocked supply summed per timestamp"""
  total: dict[int, float] = {}
  for section in (d.get("documentedData") or {}).get("data") or []:
    for point in section["data"]:
      total[point["timestamp"]] = total.get(point["timestamp"], 0.0) + (point.get("unlocked") or 0)
  events = [event for event in (d.get("metadata") or {}).get("events") or [] if event.get("unlockType") == "cliff"]
  return {
    "slug": slug,
    "ids": d.get("defillamaIds"),
    "gecko_id": d.get("gecko_id"),
    "events": events,
    "supply": sorted(total.items()),
  }


def btcgate_unlock_fetch(pause: float = 0.2) -> pd.DataFrame:
  """download every schedule (about 370 files) and parse. slow, run it in the background once a day"""
  slugs = btcgate_ann_get(LLAMA_UNLOCK_LIST, 60) or []
  protocols = btcgate_ann_get(LLAMA_PROTOCOLS, 120) or []
  gecko = btcgate_ann_get(COINGECKO_LIST, 60) or []
  protocol_symbols = {str(protocol["id"]): (protocol.get("symbol") or "").upper() for protocol in protocols}
  gecko_symbols = {entry["id"]: entry["symbol"].upper() for entry in gecko}
  files = []
  for slug in slugs:
    emission = btcgate_ann_get(LLAMA_UNLOCK_ONE.format(slug=slug), 60)
    if emission:
      files.append(btcgate_unlock_slim(emission, slug))  # a raw file is ~1 MB, keep only what the parser needs
    time.sleep(pause)
  return btcgate_unlock_parse(files, protocol_symbols, gecko_symbols)


def btcgate_unlock_sync(db_path: str, max_age_secs: int = UNLOCK_REFRESH_SECS) -> int:
  """refresh table unlocks when older than max_age_secs, returns the number of events stored (0 = not refreshed)"""
  with btcgate_db(db_path) as con:
    con.execute("create table if not exists unlock_polls (at real)")
    row = con.execute("select max(at) from unlock_polls").fetchone()
  if row and row[0] and time.time() - row[0] < max_age_secs:
    return 0
  events = btcgate_unlock_fetch()
  if not len(events):
    return 0
  with btcgate_db(db_path) as con:  # schedules get revised, keep the latest full copy
    con.execute("drop table if exists unlocks")
    con.execute("create table unlocks (coin text, day text, size real, slug text)")
    con.executemany(
      "insert into unlocks values (?,?,?,?)",
      [(event.coin, str(event.day), float(event.size), event.slug) for event in events.itertuples()],
    )
    con.execute("insert into unlock_polls values (?)", (time.time(),))
  return len(events)


def btcgate_unlock_load(db_path: str) -> pd.DataFrame:
  try:
    with btcgate_db(db_path) as con:
      events = pd.read_sql("select coin, day, size, slug from unlocks", con)
    events["day"] = pd.to_datetime(events["day"], utc=True)
    return events
  except Exception:  # noqa: BLE001
    return pd.DataFrame(columns=["coin", "day", "size", "slug"])


def btcgate_unlock_flag(
  dates: pd.Series,
  coin: str,
  events: pd.DataFrame,
  min_size: float = 0.05,
  before_days: int = 7,
  after_days: int = 1,
  prefix: str = "btcgate_",
) -> pd.DataFrame:
  """unlock = 1 from 7 days before a big unlock to the day after, unlock_days = days to the next one (known ahead)"""
  coin = re.sub(r"^1000+", "", coin.upper())
  times = pd.DatetimeIndex(pd.to_datetime(dates, utc=True)).as_unit("ns").asi8
  days = (
    np.sort(
      pd.DatetimeIndex(events.loc[(events["coin"] == coin) & (events["size"] >= min_size), "day"]).as_unit("ns").asi8
    )
    if len(events)
    else np.array([], dtype=np.int64)
  )
  day_ns = 86_400_000_000_000
  flag = np.zeros(len(times), dtype="int8")
  to_next = np.full(len(times), np.nan)
  if len(days):
    nxt = np.searchsorted(days, times - after_days * day_ns, side="right")  # first unlock whose window has not ended
    has = nxt < len(days)
    start = np.where(has, days[np.minimum(nxt, len(days) - 1)] - before_days * day_ns, np.iinfo(np.int64).max)
    flag = (has & (times >= start)).astype("int8")
    upcoming = np.searchsorted(days, times, side="right")
    to_next = np.where(upcoming < len(days), (days[np.minimum(upcoming, len(days) - 1)] - times) / day_ns, np.nan)
  return pd.DataFrame(
    {prefix + "unlock": flag, prefix + "unlock_days": to_next}, index=dates.index if hasattr(dates, "index") else None
  )
