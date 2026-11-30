"""live mode: keep the last loaded rows of each store read (candles, open interest, funding) in memory, so a 5m pass
reads only the newest rows instead of the whole window. every 5m pass used to re-read ~7 windows per coin from the
binance store and re-parse their dates, about a third of the worker's cpu

a read returns exactly what the uncached loader returns for the same `since`. each call re-reads from the third
newest cached row on (the candle sync rewrites its last 2 steps) and counts the older rows in the store: if a sync
filled a gap there, or a column's type changed, the whole window is read again"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import pandas as pd

from .db import btcgate_db

OVERLAP = 3  # rows re-read every call: the candle sync overlaps 2 steps
IDLE_SECS = 3600  # keys not read for this long are dropped (pairs that left the whitelist)


class BTCGateReads:
  def __init__(self):
    self._rows: dict = {}  # key -> (lo, frame, last read): frame = every stored row from lo on, None = all rows
    self._lock = threading.Lock()
    self._swept = time.time()

  def get(
    self,
    key,
    load: Callable[[pd.Timestamp | None], pd.DataFrame | None],
    count: Callable[[pd.Timestamp | None, pd.Timestamp], int],
    since: pd.Timestamp | None,
    keep: pd.Timestamp | None = None,
  ) -> pd.DataFrame | None:
    """`load(since)` is the uncached read (rows from `since` on, sorted by date, None or empty if none), `count(lo, hi)`
    the stored rows in [lo, hi) (-1 if unknown). keep: also hold rows from here on for other callers of the same key"""
    with self._lock:
      now = time.time()
      if now - self._swept > IDLE_SECS / 4:
        self._rows = {k: v for k, v in self._rows.items() if now - v[2] < IDLE_SECS}
        self._swept = now
      start = since if keep is None or since is None else min(since, keep)
      entry = self._rows.get(key)
      frame = self._merge(entry, load, count) if entry is not None and self._covers(entry[0], since) else None
      lo = entry[0] if frame is not None else start
      if frame is None:
        frame = load(start)
        if frame is None or frame.empty:
          self._rows.pop(key, None)
          return frame if since == start else load(since)
      floor = start if lo is None or start is None else max(lo, start)
      if floor is not None and (lo is None or floor > lo):
        frame = frame[frame["date"] >= floor].reset_index(drop=True)
      self._rows[key] = (floor, frame, now)
      if since is not None and (floor is None or since > floor):
        frame = frame[frame["date"] >= since].reset_index(drop=True)
        if frame.empty:  # an empty read has the loader's own column types
          return load(since)
      return frame.copy()

  @staticmethod
  def _covers(lo, since) -> bool:
    return lo is None or (since is not None and lo <= since)

  @staticmethod
  def _merge(entry, load, count) -> pd.DataFrame | None:
    """the cached rows plus the store's newest, None when the cache can't be trusted (read the window again)"""
    lo, frame, _ = entry
    if len(frame) < OVERLAP:
      return None
    tail_from = frame["date"].iloc[-OVERLAP]
    head = frame[frame["date"] < tail_from]
    if count(lo, tail_from) != len(head):  # a sync added rows before the tail
      return None
    tail = load(tail_from)
    if tail is None or tail.empty or not tail.dtypes.equals(frame.dtypes):
      return None
    return pd.concat([head, tail], ignore_index=True)


def btcgate_count(db_path: str, table: str, where: str, args: tuple, lo: pd.Timestamp | None, hi: pd.Timestamp) -> int:
  """stored rows of `table` matching `where` with lo <= date < hi (lo None: from the first), -1 if unknown"""
  query, params = f"select count(*) from {table} where {where} and date < ?", (*args, str(hi))
  if lo is not None:
    query, params = query + " and date >= ?", (*params, str(lo))
  try:
    with btcgate_db(db_path) as con:
      return con.execute(query, params).fetchone()[0]
  except Exception:  # noqa: BLE001  no table yet
    return -1
