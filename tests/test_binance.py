"""binance signal source: symbols, candle parsing, storage (python -m tests.test_binance; --live hits the api)"""

import os
import sys
import tempfile

import pandas as pd

from btcgate import btcgate_bn_listed, btcgate_bn_load, btcgate_bn_symbol, btcgate_bn_sync
from btcgate.binance import btcgate_bn_frame, btcgate_bn_store

assert btcgate_bn_symbol("SOL/USDT:USDT") == "SOLUSDT"
assert btcgate_bn_symbol("SHIB1000/USDT:USDT") == "1000SHIBUSDT"  # bybit and binance name it differently
rows = [[1759000000000, "1", "2", "0.5", "1.5", "100", 0, "150", 10, "60", "90", "0"]]
bars = btcgate_bn_frame(rows)
assert bars.iloc[0][["open", "close", "volume", "taker_buy"]].tolist() == [1.0, 1.5, 100.0, 60.0]
db = os.path.join(tempfile.mkdtemp(), "bn.sqlite")
assert btcgate_bn_store(db, "SOL/USDT:USDT", "5m", bars) == 1
back = btcgate_bn_load(db, "SOL/USDT:USDT", "5m")
assert len(back) == 1 and back.taker_buy.iloc[0] == 60.0 and str(back.date.dt.tz) == "UTC"
assert btcgate_bn_load(db, "SOL/USDT:USDT", "1h").empty
print("[binance] symbols, candle rows (taker buy = column 9), store / load: ok")

if "--live" in sys.argv:
  assert btcgate_bn_listed("BTC/USDT:USDT") and not btcgate_bn_listed("NOTACOIN/USDT:USDT")
  n_bars = btcgate_bn_sync(db, "BTC/USDT:USDT", "5m", 1)
  last = btcgate_bn_load(db, "BTC/USDT:USDT", "5m").date.max()
  assert last + pd.Timedelta(minutes=5) <= pd.Timestamp.now(tz="UTC"), "the forming candle must not be stored"
  print(f"[binance] live: {n_bars} closed 5m bars, newest {last}")

# connections are closed: 500 loads must not leave 500 open file handles (the live bot hit its 1024 limit)
if os.path.isdir("/proc/self/fd"):
  before = len(os.listdir("/proc/self/fd"))
  for _ in range(500):
    btcgate_bn_load(db, "SOL/USDT:USDT", "5m")
    btcgate_bn_store(db, "SOL/USDT:USDT", "5m", bars)
  after = len(os.listdir("/proc/self/fd"))
  assert after - before < 5, f"leaked {after - before} file handles"
  print(f"[binance] 1000 opens, open file handles {before} -> {after}: connections are closed")
