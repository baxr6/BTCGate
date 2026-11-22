"""deribit dvol (btc options implied volatility) jump: up >= 5 % over 6 hours. big 4h moves 2.2-3.8x as likely on top
of turbulence (2021-23 / 2024-25 / 2026). market wide, size not direction. public api, no key"""

from __future__ import annotations

import time

import numpy as np
import pandas as pd

from .announcements import btcgate_ann_get
from .db import btcgate_db

DERIBIT_DVOL = (
  "https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={currency}&start_timestamp={start}"
  "&end_timestamp={end}&resolution=3600"
)
DVOL_START_MS = 1614556800000  # 2021-03-01, hourly history starts here


def btcgate_dvol_fetch(currency: str = "BTC", start_ms: int = DVOL_START_MS) -> pd.DataFrame:
  """hourly dvol bars from start_ms to now (date = the hour's open, close = its last value), newest pages first"""
  rows, end = [], int(time.time() * 1000)
  while end > start_ms:
    page = btcgate_ann_get(DERIBIT_DVOL.format(currency=currency, start=start_ms, end=end), 60)
    result = (page or {}).get("result") or {}
    rows += result.get("data") or []
    if not result.get("continuation") or not result.get("data"):
      break
    end = result["continuation"]
    time.sleep(0.2)
  out = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close"]).drop_duplicates("ts").sort_values("ts")
  return out[["ts", "close"]].reset_index(drop=True)


def btcgate_dvol_sync(db_path: str, currency: str = "BTC") -> int:
  """keep table dvol current: full history the first time, then from the last stored hour. returns rows written"""
  with btcgate_db(db_path) as con:
    con.execute("create table if not exists dvol (currency text, ts int, close real, primary key (currency, ts))")
    last = con.execute("select max(ts) from dvol where currency = ?", (currency,)).fetchone()[0]
  bars = btcgate_dvol_fetch(currency, int(last) - 3 * 3_600_000 if last else DVOL_START_MS)
  if not len(bars):
    return 0
  with btcgate_db(db_path) as con:  # the newest hour is still forming, later syncs overwrite it
    con.executemany(
      "insert or replace into dvol values (?,?,?)",
      [(currency, int(bar.ts), float(bar.close)) for bar in bars.itertuples()],
    )
  return len(bars)


def btcgate_dvol_load(db_path: str, currency: str = "BTC") -> pd.DataFrame:
  try:
    with btcgate_db(db_path) as con:
      return pd.read_sql("select ts, close from dvol where currency = ? order by ts", con, params=(currency,))
  except Exception:  # noqa: BLE001
    return pd.DataFrame(columns=["ts", "close"])


def btcgate_dvol_flag(
  dates: pd.Series,
  dvol: pd.DataFrame,
  hours: int = 6,
  jump: float = 0.05,
  tf_minutes: int = 5,
  prefix: str = "btcgate_",
) -> pd.DataFrame:
  """dvol_6h = change of dvol over the last `hours` closed hours, dvol_jump = 1 when it is >= jump.
  an hour counts from the candle that closes with it (no peeking into the forming hour)"""
  candle_open = pd.DatetimeIndex(pd.to_datetime(dates, utc=True))
  change = np.full(len(candle_open), np.nan)
  if len(dvol):
    hourly = pd.Series(
      dvol["close"].to_numpy(dtype=float),
      index=pd.to_datetime(dvol["ts"].to_numpy(dtype=np.int64), unit="ms", utc=True),
    )
    hourly = hourly[~hourly.index.duplicated(keep="last")].sort_index().asfreq("1h")
    moved = (hourly / hourly.shift(hours) - 1).dropna()
    usable_ns = (moved.index + pd.Timedelta(hours=1)).as_unit("ns").asi8  # known once the hour has closed
    close_ns = (candle_open + pd.Timedelta(minutes=tf_minutes)).as_unit("ns").asi8
    last = np.searchsorted(usable_ns, close_ns, side="right") - 1
    fresh = (last >= 0) & (close_ns - usable_ns[np.maximum(last, 0)] < 2 * 3_600_000_000_000)  # stale feed -> no value
    change = np.where(fresh, moved.to_numpy()[np.maximum(last, 0)], np.nan)
  return pd.DataFrame(
    {prefix + "dvol_6h": change, prefix + "dvol_jump": (np.nan_to_num(change, nan=0.0) >= jump).astype("int8")},
    index=dates.index if hasattr(dates, "index") else None,
  )
