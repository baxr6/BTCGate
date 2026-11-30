"""live read cache: every cached read equals the uncached loader, through new candles, rewritten last candles, gaps
filled later, a moving window, open interest and funding (python -m tests.test_reads)"""

import os
import sqlite3
import tempfile

import numpy as np
import pandas as pd

from btcgate.binance import btcgate_bn_funding_load, btcgate_bn_load, btcgate_bn_store
from btcgate.engine import BTCGateEngine
from btcgate.oi import btcgate_oi_load, btcgate_oi_store
from btcgate.reads import OVERLAP, BTCGateReads, btcgate_count

rng = np.random.default_rng(7)
now = pd.Timestamp.now(tz="UTC").floor("5min")
STEP = {"5m": "5min", "15m": "15min", "1h": "1h", "4h": "4h", "1d": "1D"}
BTC, LOW, GAPS, EMPTY = "BTC/USDT:USDT", "LOW/USDT:USDT", "GAPS/USDT:USDT", "NONE/USDT:USDT"


def bars(dates, volume=None) -> pd.DataFrame:
  close = 100 + rng.standard_normal(len(dates)).cumsum()
  vol = rng.random(len(dates)) * 1e3 if volume is None else np.full(len(dates), volume)
  return pd.DataFrame(
    {"date": dates, "open": close, "high": close + 1, "low": close - 1, "close": close, "volume": vol, "taker_buy": vol / 2}
  )


def engine_on(db: str) -> BTCGateEngine:
  engine = object.__new__(BTCGateEngine)
  engine.bn_db, engine.oi_days, engine._reads = db, 30, BTCGateReads()
  return engine


folder = tempfile.mkdtemp()
db = os.path.join(folder, "bn.sqlite")
assert btcgate_count(db, "kline", "pair = ?", (BTC,), None, now) == -1  # no table yet
for pair in (BTC, LOW, GAPS):
  for tf, days in BTCGateEngine.BN_DAYS.items():
    dates = pd.date_range(now - pd.Timedelta(days=days + 5), now - pd.Timedelta(STEP[tf]), freq=STEP[tf])
    frame = bars(dates, 0.0 if pair == LOW else None)
    if pair == GAPS:
      frame = frame[(np.arange(len(frame)) // 7) % 3 != 1]  # every third run of 7 candles missing
    btcgate_bn_store(db, pair, tf, frame)
engine = engine_on(db)
checks = 0


def check(pair: str, tf: str, since=None):
  global checks
  since = now - pd.Timedelta(days=BTCGateEngine.BN_DAYS[tf]) if since is None else since
  got = engine.btcgate_bn_read(pair, tf, since)
  pd.testing.assert_frame_equal(got, btcgate_bn_load(db, pair, tf, since), check_exact=True)
  checks += 1
  return got


for pair in (BTC, LOW, GAPS, EMPTY):
  for tf in BTCGateEngine.BN_DAYS:
    check(pair, tf)  # cold
    check(pair, tf)  # warm, nothing new
    check(pair, tf, now - pd.Timedelta(days=BTCGateEngine.BN_DAYS[tf]) + pd.Timedelta(days=1))  # a later since

# the next candle closes, the sync rewrites the last two with other values, a gap is filled further back
for pair in (BTC, LOW, GAPS):
  for tf in BTCGateEngine.BN_DAYS:
    last = btcgate_bn_load(db, pair, tf)["date"].iloc[-1]
    btcgate_bn_store(db, pair, tf, bars([last + pd.Timedelta(STEP[tf])]))
    check(pair, tf)
    tail = btcgate_bn_load(db, pair, tf).tail(2)[["date"]]
    btcgate_bn_store(db, pair, tf, bars(tail["date"]))
    check(pair, tf)
    if pair == GAPS:
      have = set(btcgate_bn_load(db, pair, tf)["date"])
      window = pd.date_range(now - pd.Timedelta(days=BTCGateEngine.BN_DAYS[tf]) + pd.Timedelta(days=1), last, freq=STEP[tf])
      hole = [date for date in window if date not in have][:3]
      btcgate_bn_store(db, pair, tf, bars(hole))
      check(pair, tf)
# the 5m frame's since (signal_5m), inside and before the cached window
check(BTC, "5m", now - pd.Timedelta(minutes=5 * 2450))
check(BTC, "5m", now - pd.Timedelta(days=12))
check(BTC, "5m")
# a caller changing its frame does not change the cache
got = check(BTC, "1h")
got.loc[:, "close"] = -1.0
got.drop(got.index[:5], inplace=True)
check(BTC, "1h")
print(f"[reads] candles: {checks} cached reads identical to the store's (3 coins + an empty one, 5 timeframes, new, rewritten"
      " and back-filled candles, later and earlier since)")

# a warm read asks the store only for its last rows
loaded = []
reads = BTCGateReads()


def load(start):
  out = btcgate_bn_load(db, BTC, "5m", start)
  loaded.append(len(out))
  return out


since = now - pd.Timedelta(days=10)
count = lambda lo, hi: btcgate_count(db, "kline", "pair = ? and tf = ?", (BTC, "5m"), lo, hi)  # noqa: E731
reads.get("k", load, count, since)
last = btcgate_bn_load(db, BTC, "5m")["date"].iloc[-1]
btcgate_bn_store(db, BTC, "5m", bars([last + pd.Timedelta("5min")]))
reads.get("k", load, count, since)
print(f"[reads] warm read: rows loaded {loaded[0]} cold, {loaded[1]} warm")
assert loaded[0] > 2000 and loaded[1] == OVERLAP + 1

# open interest: 1h baseline + 5m, snapshots appended and filled in further back (insert or ignore)
oi_dates = pd.date_range(now - pd.Timedelta(days=45), now, freq="1h").append(
  pd.date_range(now - pd.Timedelta(days=1), now, freq="5min")
).unique()
for pair in (BTC, GAPS):
  dates = oi_dates if pair == BTC else oi_dates[(np.arange(len(oi_dates)) // 5) % 2 == 0]
  btcgate_oi_store(db, pair, pd.DataFrame({"date": dates, "open_interest": rng.random(len(dates)) * 1e6}))
frame_start = now - pd.Timedelta(minutes=5 * 2450)
oi_checks = 0
for step in range(4):
  for pair in (BTC, GAPS, EMPTY):
    for since in (frame_start - pd.Timedelta(days=31), frame_start - pd.Timedelta(days=30), frame_start):
      pd.testing.assert_frame_equal(engine.btcgate_oi_read(db, pair, since), btcgate_oi_load(db, pair, since), check_exact=True)
      oi_checks += 1
  new = [now + pd.Timedelta(minutes=5 * (step + 1))]
  if step == 2:
    new += list(pd.date_range(now - pd.Timedelta(days=20), periods=30, freq="5min"))  # back-filled 5m snapshots
  for pair in (BTC, GAPS):
    btcgate_oi_store(db, pair, pd.DataFrame({"date": new, "open_interest": rng.random(len(new))}))
print(f"[reads] open interest: {oi_checks} cached reads identical (appended and back-filled snapshots)")

# funding: every settlement, appended and back-filled
with sqlite3.connect(db) as con:
  con.execute("create table funding (pair text, date text, rate real, primary key (pair, date))")
  settle = pd.date_range(now - pd.Timedelta(days=800), now, freq="8h")
  con.executemany("insert into funding values (?,?,?)", [(BTC, str(date), float(i)) for i, date in enumerate(settle)])
assert engine.btcgate_bn_funding_read(EMPTY) is None and btcgate_bn_funding_load(db, EMPTY) is None
for step in range(3):
  pd.testing.assert_frame_equal(engine.btcgate_bn_funding_read(BTC), btcgate_bn_funding_load(db, BTC), check_exact=True)
  with sqlite3.connect(db) as con:
    con.execute("insert into funding values (?,?,?)", (BTC, str(now + pd.Timedelta(hours=8 * (step + 1))), 0.5))
    if step == 1:
      con.execute("insert into funding values (?,?,?)", (BTC, str(settle[50] + pd.Timedelta(hours=1)), 9.0))
pd.testing.assert_frame_equal(engine.btcgate_bn_funding_read(BTC), btcgate_bn_funding_load(db, BTC), check_exact=True)
print("[reads] funding: cached reads identical (appended and back-filled settlements)")
