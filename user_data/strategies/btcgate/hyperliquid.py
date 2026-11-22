"""hyperliquid snapshots every hour to build our own oi / funding history"""

from __future__ import annotations

import json
import time
import urllib.request

import pandas as pd
from .db import btcgate_db

HL_INFO = "https://api.hyperliquid.xyz/info"
HL_COLUMNS = [
  "ts",
  "fetched",
  "coin",
  "delisted",
  "max_leverage",
  "funding",
  "premium",
  "open_interest",
  "open_interest_usd",
  "mark_px",
  "oracle_px",
  "mid_px",
  "prev_day_px",
  "day_ntl_vlm",
  "day_base_vlm",
  "impact_bid",
  "impact_ask",
]


def btcgate_hl_post(body: dict, timeout: int = 30):
  """post to the hyperliquid info endpoint with retries"""
  data = json.dumps(body).encode()
  for attempt in range(5):
    try:
      request = urllib.request.Request(HL_INFO, data=data, headers={"Content-Type": "application/json"})
      with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())
    except Exception:  # noqa: BLE001
      time.sleep(2 * (attempt + 1))
  return None


def btcgate_hl_asset_ctxs() -> pd.DataFrame | None:
  """one snapshot of every hl perp for the current hour"""
  response = btcgate_hl_post({"type": "metaAndAssetCtxs"})
  if not response or len(response) != 2:
    return None
  meta, contexts = response
  now = pd.Timestamp.now(tz="UTC")
  rows = []
  for asset, ctx in zip(meta["universe"], contexts, strict=False):
    num = lambda key, ctx=ctx: float(ctx[key]) if ctx.get(key) not in (None, "") else None  # noqa: E731
    impact = ctx.get("impactPxs") or [None, None]
    open_interest, mark = num("openInterest"), num("markPx")
    rows.append(
      {
        "ts": now.floor("1h"),
        "fetched": now,
        "coin": asset["name"],
        "delisted": bool(asset.get("isDelisted", False)),
        "max_leverage": asset.get("maxLeverage"),
        "funding": num("funding"),
        "premium": num("premium"),
        "open_interest": open_interest,
        "open_interest_usd": open_interest * mark if open_interest is not None and mark is not None else None,
        "mark_px": mark,
        "oracle_px": num("oraclePx"),
        "mid_px": num("midPx"),
        "prev_day_px": num("prevDayPx"),
        "day_ntl_vlm": num("dayNtlVlm"),
        "day_base_vlm": num("dayBaseVlm"),
        "impact_bid": float(impact[0]) if impact[0] else None,
        "impact_ask": float(impact[1]) if impact[1] else None,
      }
    )
  return pd.DataFrame(rows, columns=HL_COLUMNS)


def btcgate_hl_archive(db_path: str) -> int:
  """save one snapshot to hl_ctx, returns rows written"""
  df = btcgate_hl_asset_ctxs()
  if df is None or df.empty:
    return 0
  with btcgate_db(db_path) as con:
    con.execute(
      "create table if not exists hl_ctx (ts text, fetched text, coin text, delisted int, max_leverage int,"
      " funding real, premium real, open_interest real, open_interest_usd real, mark_px real, oracle_px real,"
      " mid_px real, prev_day_px real, day_ntl_vlm real, day_base_vlm real, impact_bid real, impact_ask real,"
      " primary key (ts, coin))"
    )
    rows = [
      tuple(
        str(value) if isinstance(value, pd.Timestamp) else (int(value) if isinstance(value, bool) else value)
        for value in row
      )
      for row in df.itertuples(index=False)
    ]
    con.executemany(f"insert or replace into hl_ctx values ({','.join('?' * len(HL_COLUMNS))})", rows)
  return len(df)


def btcgate_hl_load(db_path: str, coin: str | None = None) -> pd.DataFrame:
  """read the hl archive back, optionally one coin"""
  with btcgate_db(db_path) as con:
    query = "select * from hl_ctx" + (" where coin = ?" if coin else "") + " order by ts"
    df = pd.read_sql(query, con, params=(coin,) if coin else None)
  df["ts"] = pd.to_datetime(df["ts"], utc=True)
  return df.set_index("ts")
