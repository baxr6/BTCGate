"""sqlite connections that are always closed. `with sqlite3.connect(p) as con` only commits, it leaves the file handle
open until garbage collection; a live bot opening the store per pair and candle ran out of file handles"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def btcgate_db(path: str, **kwargs) -> Iterator[sqlite3.Connection]:
  """commit on success, roll back on error, always close. WAL + 30 s busy timeout: ~10 monitor threads share one file and
  the default rollback journal (readers block the writer, 5 s timeout) dropped liquidation batches (database is locked)"""
  kwargs.setdefault("timeout", 30.0)
  con = sqlite3.connect(path, **kwargs)
  if "mode=ro" not in str(path):
    con.execute("pragma journal_mode=wal")  # persistent in the file, a no-op once set
  try:
    with con:
      yield con
  finally:
    con.close()
