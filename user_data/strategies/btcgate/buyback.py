"""holder revenue: what a protocol hands back to its token holders (buybacks, burns or staking payouts) from defillama's
public fees data, as % of the token's market cap per year. information for the scanner only, never tested as a signal"""

from __future__ import annotations

import re
import time

import pandas as pd

from .announcements import btcgate_ann_get
from .db import btcgate_db

LLAMA_HOLDERS = (
  "https://api.llama.fi/overview/fees?dataType=dailyHoldersRevenue"
  "&excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true"
)
LLAMA_PROTOCOLS = "https://api.llama.fi/protocols"
COINGECKO_MARKETS = "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=250&page={page}"
BUYBACK_REFRESH_SECS = 86400
BUYBACK_MIN_PCT = 1.0  # below this a coin shows nothing (link, near: well under 1 %/yr)


def btcgate_buyback_parse(entries: list[dict], protocols: list[dict], markets: list[dict]) -> pd.DataFrame:
  """overview entries -> one row per token: holder revenue per day (last 30 days), market cap, % of market cap per year.
  a token's sub-protocols (hyperliquid perps + spot, uniswap v3 + v4) add up; the market cap is the biggest coin with
  that symbol on coingecko (sub-protocols carry the symbol but no coingecko id)"""
  symbol = {str(protocol["id"]): (protocol.get("symbol") or "").upper() for protocol in protocols}
  mcap: dict[str, float] = {}
  for market in sorted(markets, key=lambda market: -(market.get("market_cap") or 0)):
    mcap.setdefault((market.get("symbol") or "").upper(), market.get("market_cap") or 0)
  per_day: dict[str, float] = {}
  names: dict[str, list[str]] = {}
  for entry in entries:
    coin = symbol.get(str(entry.get("defillamaId")), "")
    rev = entry.get("total30d") or 0
    if coin in ("", "-") or rev <= 0:
      continue
    per_day[coin] = per_day.get(coin, 0.0) + rev / 30
    names.setdefault(coin, []).append(entry.get("name", ""))
  rows = [
    (coin, revenue, mcap[coin], 100 * 365 * revenue / mcap[coin], ", ".join(names[coin]))
    for coin, revenue in per_day.items()
    if mcap.get(coin)
  ]
  out = pd.DataFrame(rows, columns=["coin", "per_day", "mcap", "pct", "src"])
  return out.sort_values("pct", ascending=False, kind="stable").reset_index(drop=True)


def btcgate_buyback_fetch(pages: int = 4) -> pd.DataFrame:
  """one overview call, the protocol list and the top 1000 coins by market cap"""
  entries = (btcgate_ann_get(LLAMA_HOLDERS, 60) or {}).get("protocols") or []
  protocols = btcgate_ann_get(LLAMA_PROTOCOLS, 120) or []
  markets = []
  for page in range(1, pages + 1):
    markets += btcgate_ann_get(COINGECKO_MARKETS.format(page=page), 60) or []
    time.sleep(3)  # coingecko's free limit
  if not entries or not protocols or not markets:
    return pd.DataFrame(columns=["coin", "per_day", "mcap", "pct", "src"])
  return btcgate_buyback_parse(entries, protocols, markets)


def btcgate_buyback_sync(db_path: str, max_age_secs: int = BUYBACK_REFRESH_SECS) -> int:
  """refresh table buyback when older than max_age_secs, returns the number of coins stored (0 = not refreshed)"""
  with btcgate_db(db_path) as con:
    con.execute("create table if not exists buyback_polls (at real)")
    row = con.execute("select max(at) from buyback_polls").fetchone()
  if row and row[0] and time.time() - row[0] < max_age_secs:
    return 0
  rows = btcgate_buyback_fetch()
  if not len(rows):
    return 0
  with btcgate_db(db_path) as con:
    con.execute("drop table if exists buyback")
    con.execute("create table buyback (coin text, per_day real, mcap real, pct real, src text)")
    con.executemany("insert into buyback values (?,?,?,?,?)", list(rows.itertuples(index=False, name=None)))
    con.execute("insert into buyback_polls values (?)", (time.time(),))
  return len(rows)


def btcgate_buyback_load(db_path: str) -> pd.DataFrame:
  try:
    with btcgate_db(db_path) as con:
      return pd.read_sql("select coin, per_day, mcap, pct, src from buyback", con)
  except Exception:  # noqa: BLE001
    return pd.DataFrame(columns=["coin", "per_day", "mcap", "pct", "src"])


def btcgate_buyback_text(coin: str, rows: pd.DataFrame) -> str:
  """the scanner line for a coin, empty below BUYBACK_MIN_PCT"""
  row = rows[rows["coin"] == re.sub(r"^1000+", "", coin.upper())]
  if not len(row) or row["pct"].iloc[0] < BUYBACK_MIN_PCT:
    return ""
  row = row.iloc[0]
  return (f"💸 hands {row['pct']:.1f} %/yr of its market cap to holders (${row['per_day'] / 1e6:.2f}M/day buybacks or "
          "staking payouts, untested)")
