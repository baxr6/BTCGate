"""oi store: loads by pair use the (pair, date) index, also on a store made before it (python -m tests.test_oi_store)"""

import sqlite3
import tempfile
from pathlib import Path

import pandas as pd

from btcgate.oi import btcgate_oi_load, btcgate_oi_store

dates = pd.date_range("2026-01-01", periods=48, freq="1h", tz="UTC")
with tempfile.TemporaryDirectory() as folder:
  db = str(Path(folder) / "oi.sqlite")
  # a store from before the index: table only, rows for two coins
  with sqlite3.connect(db) as con:
    con.execute("create table oi (date text, pair text, open_interest real, primary key (date, pair))")
    con.executemany(
      "insert into oi values (?,?,?)",
      [(str(date), pair, float(i)) for i, date in enumerate(dates) for pair in ("A/USDT:USDT", "B/USDT:USDT")],
    )
  before = btcgate_oi_load(db, "A/USDT:USDT", dates[10])
  added = btcgate_oi_store(
    db, "A/USDT:USDT", pd.DataFrame({"date": [dates[-1] + pd.Timedelta(hours=1)], "open_interest": [99.0]})
  )
  with sqlite3.connect(db) as con:
    plan = " ".join(
      row[-1] for row in con.execute("explain query plan select * from oi where pair = 'A' and date >= '2026'")
    )
  after = btcgate_oi_load(db, "A/USDT:USDT", dates[10])
  print(f"[oi store] added {added}, plan: {plan}")
  assert added == 1 and "oi_pair_date" in plan
  assert after.iloc[:-1].equals(before) and after["open_interest"].iloc[-1] == 99.0 and len(before) == 38
  assert btcgate_oi_load(db, "B/USDT:USDT")["open_interest"].tolist() == [float(i) for i in range(48)]
