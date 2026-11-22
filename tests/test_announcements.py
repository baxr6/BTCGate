"""announcement locks: parser, lock timing, causality, live == backtest (python -m tests.test_announcements [--live])"""

import os
import sys
import tempfile

import pandas as pd

from btcgate import btcgate_ann_flag, btcgate_ann_locks, btcgate_ann_parse, btcgate_ann_sync, btcgate_ann_load
from btcgate.validate import btcgate_check_causality

MS = lambda stamp: int(pd.Timestamp(stamp, tz="UTC").value // 10**6)  # noqa: E731

# real titles, one of each shape
ARTICLES = [
  {
    "src": "binance_delist",
    "id": "1",
    "t": MS("2026-09-01 03:00"),
    "title": "Binance Will Delist ICX, SCRT, STORJ on 2026-09-03",
  },
  {
    "src": "binance_delist",
    "id": "2",
    "t": MS("2026-07-20 07:00"),
    "title": "Binance Futures Will Delist USDⓈ-M AERGOUSDT Perpetual Contract (2026-07-24)",
  },
  {
    "src": "binance_delist",
    "id": "3",
    "t": MS("2026-09-22 06:00"),
    "title": "Notice of Removal of Spot Trading Pairs - 2026-09-25",
  },
  {
    "src": "binance_news",
    "id": "4",
    "t": MS("2026-07-24 03:00"),
    "title": "Binance Will Extend the Monitoring Tag to Include ACX, LSK & STX on 2026-07-24",
  },
  {
    "src": "binance_news",
    "id": "5",
    "t": MS("2026-08-30 02:00"),
    "title": "Binance Will Remove the Monitoring Tag for LSK on 2026-08-30",
  },
  {"src": "binance_news", "id": "6", "t": MS("2026-09-01 07:00"), "title": "Binance Will Delist ACX on 2026-09-05"},
  {"src": "upbit", "id": "7", "t": MS("2026-09-22 06:00"), "title": "소폰(SOPH) 거래 유의 종목 지정 안내"},
  {"src": "upbit", "id": "8", "t": MS("2026-09-22 07:00"), "title": "인젝티브(INJ) 거래 유의 종목 지정 해제 안내"},
  {"src": "binance_delist", "id": "9", "t": MS("2026-09-01 07:00"), "title": "Binance Will Delist ACX on 2026-09-05"},
]


def check_parser():
  events = btcgate_ann_parse(ARTICLES)
  got = {(row.coin, row.kind, row.action) for row in events.itertuples()}
  want = {
    ("ICX", "delist", "on"),
    ("SCRT", "delist", "on"),
    ("STORJ", "delist", "on"),
    ("ACX", "tag", "on"),
    ("LSK", "tag", "on"),
    ("STX", "tag", "on"),
    ("LSK", "tag", "off"),
    ("SOPH", "warn", "on"),
    ("INJ", "warn", "off"),
    ("ACX", "delist", "on"),
  }
  assert got == want, (got - want, want - got)
  assert "AERGO" not in set(events.coin), "a futures contract removal is not a coin delisting"
  print(f"[parser] {len(events)} events, pair removals, contract removals and news-catalog delists ignored: ok")
  return events


def check_timing(events):
  # announcement at 07:00 on the dot, 5m candles, 60s poll lag
  dates = pd.Series(pd.date_range("2026-09-01 06:40", periods=12, freq="5min", tz="UTC"))
  flags = btcgate_ann_flag(dates, "ACX", events)
  kind_at = dict(zip(dates.dt.strftime("%H:%M"), flags["btcgate_lock_kind"], strict=True))
  assert kind_at["06:55"] == 2, kind_at  # tag on since july, not delist yet (06:55 candle closes 07:00, minus lag)
  assert kind_at["07:00"] == 3, kind_at  # delist wins from the candle that closes 07:05
  lsk = btcgate_ann_flag(pd.Series(pd.to_datetime(["2026-08-01", "2026-08-31"], utc=True)), "LSK", events)
  assert list(lsk["btcgate_lock"]) == [1, 0], lsk  # tag removed on 08-30
  assert btcgate_ann_flag(dates, "1000ACX", events)["btcgate_lock_kind"].iloc[-1] == 3  # 1000x tickers map to the coin
  locks = btcgate_ann_locks(events, pd.Timestamp("2026-09-23", tz="UTC"))
  assert locks["ACX"][0] == "delist" and "LSK" not in locks and "INJ" not in locks and locks["SOPH"][0] == "warn"
  print("[timing] lag, priority, tag removal, 1000x prefix, current locks: ok")


def check_causal(events):
  df = pd.DataFrame({"date": pd.date_range("2026-06-01", "2026-09-30", freq="5min", tz="UTC")})
  df = df.set_index(df["date"])
  flag_fn = lambda frame: btcgate_ann_flag(frame["date"], "ACX", events).set_index(frame.index)  # noqa: E731
  checks = btcgate_check_causality(flag_fn, df, ["btcgate_lock", "btcgate_lock_kind"], n_points=25, min_rows=1000)
  assert checks["ok"].all(), checks[~checks["ok"]]
  part = flag_fn(df.iloc[5000:])
  full = flag_fn(df).iloc[5000:]
  assert (part["btcgate_lock_kind"].to_numpy() == full["btcgate_lock_kind"].to_numpy()).all()
  print(f"[causal] {len(checks)} truncation checks + sliding window identical: ok")


def check_live():
  db = os.path.join(tempfile.mkdtemp(), "ann.sqlite")
  n_articles = btcgate_ann_sync(db, since="2026-06-01")
  events = btcgate_ann_parse(btcgate_ann_load(db))
  locks = btcgate_ann_locks(events)
  print(f"[live] {n_articles} articles, {len(events)} events since 2026-06, {len(locks)} coins locked now:")
  for coin, (kind, since) in sorted(locks.items(), key=lambda item: item[1][1], reverse=True)[:15]:
    print(f"  {coin:10} {kind:6} since {since:%Y-%m-%d %H:%M}")


def check_hacks():
  """small-chain hack: native token locked from the next UTC day for 7 days; busy / multi-chain / big coins never"""
  stamp = MS("2026-09-23 15:00")
  rows = [{"src": "defillama_hack", "id": f"b{i}", "t": stamp, "title": "Busy||x"} for i in range(51)]  # 51 hacks: busy
  rows += [
    {"src": "defillama_hack", "id": "n", "t": stamp, "title": "Neutron|NTRN|Astroport"},
    {"src": "defillama_hack", "id": "m", "t": stamp, "title": "Neutron,Osmosis||Bridge"},
    {"src": "defillama_hack", "id": "e", "t": stamp, "title": "Ethereum|ETH|Big"},
    {"src": "defillama_hack", "id": "c", "t": stamp, "title": "Busy|BUSY|Chain"},
  ]
  events = btcgate_ann_parse(rows)
  assert set(events.coin) == {"NTRN"}, f"only the small single-chain token, got {set(events.coin)}"
  dates = pd.Series(
    pd.to_datetime(["2026-09-23 23:55", "2026-09-24 00:00", "2026-09-30 23:55", "2026-10-01 00:00"], utc=True)
  )
  lock = btcgate_ann_flag(dates, "NTRN", events)
  assert lock.btcgate_lock.tolist() == [0, 1, 1, 0], lock.btcgate_lock.tolist()
  assert set(lock.btcgate_lock_kind[lock.btcgate_lock == 1]) == {4}
  assert btcgate_ann_locks(events, pd.Timestamp("2026-09-25", tz="UTC"))["NTRN"][0] == "hack"
  assert "NTRN" not in btcgate_ann_locks(events, pd.Timestamp("2026-10-02", tz="UTC"))
  # the protocol's own token: locked on any chain (NEAR Intents was filed under busy BSC), big coins still never
  own = rows + [
    {"src": "defillama_hack_own", "id": "ni", "t": stamp, "title": "Busy|NEAR|NEAR Intents"},
    {"src": "defillama_hack_own", "id": "eo", "t": stamp, "title": "Ethereum|ETH|Big"},
  ]
  events = btcgate_ann_parse(own)
  assert set(events.coin) == {"NTRN", "NEAR"}, f"own token added, ETH skipped, got {set(events.coin)}"
  assert btcgate_ann_flag(dates, "NEAR", events).btcgate_lock.tolist() == [0, 1, 1, 0]
  print("[hacks] small chain + the protocol's own token, locked next UTC day -> +7 days, kind 4, off after")


def check_okx():
  """okx spot delistings -> kind okx_delist (paper short only, never a lock); several / perpetual titles ignored"""
  stamp = MS("2026-09-22 08:00")
  rows = [
    {"src": "okx_delist", "id": "o1", "t": stamp, "title": "OKX to delist DORA, ICX, STORJ, ZEUS and ELF spot trading pairs"},
    {"src": "okx_delist", "id": "o2", "t": stamp, "title": "OKX to delist several spot trading pairs"},
    {"src": "okx_delist", "id": "o3", "t": stamp, "title": "OKX to delist perpetual futures for WAXP"},
  ]
  events = btcgate_ann_parse(rows)
  assert sorted(events.coin) == ["DORA", "ELF", "ICX", "STORJ", "ZEUS"] and set(events.kind) == {"okx_delist"}, events
  assert btcgate_ann_locks(events, pd.Timestamp("2026-09-23", tz="UTC")) == {}
  print("[okx] spot delistings parsed as okx_delist, not a lock")


def check_venues():
  """other venues' notices -> venue_delist / venue_perp, information only: never a lock; product removals skipped;
  exchange names, clock times and contract suffixes are not coins"""
  stamp = MS("2026-09-22 08:00")
  rows = [
    {"src": "bybit_delist", "id": "b1", "t": stamp, "title": "Delisting of ICXUSDT Perpetual Contract"},
    {"src": "bybit_delist", "id": "b2", "t": stamp, "title": "Delisting of L3,VIC"},
    {"src": "htx_delist", "id": "h1", "t": stamp, "title": "HTX to Delist KIOXIA/USDT Perpetual Futures at 10:00AM UTC"},
    {"src": "kucoin_delist", "id": "k1", "t": stamp, "title": "KuCoin Earn Will Delist Two Project Coins"},
    {"src": "bitget_delist", "id": "g1", "t": stamp, "title": "Bitget to delay the delisting of FHE, DRIFT from spot trading"},
    {"src": "bitvavo_delist", "id": "v1", "t": stamp, "title": "Bitvavo will delist ICON (ICX)"},
    {"src": "kraken_status", "id": "x1", "t": stamp, "title": "Kraken ACA/EUR cancel_only"},
  ]
  events = btcgate_ann_parse(rows)
  got = {(event.src, event.coin, event.kind) for event in events.itertuples()}
  want = {("bybit_delist", "ICX", "venue_perp"), ("bybit_delist", "L3", "venue_delist"), ("bybit_delist", "VIC", "venue_delist"),
          ("htx_delist", "KIOXIA", "venue_perp"), ("bitvavo_delist", "ICX", "venue_delist"), ("kraken_status", "ACA", "venue_delist")}
  assert got == want, got
  assert btcgate_ann_locks(events, pd.Timestamp("2026-09-23", tz="UTC")) == {}
  print("[venues] 6 venues + kraken status parsed as information, skips and noise filtered, no locks")


def main():
  check_hacks()
  check_okx()
  check_venues()
  events = check_parser()
  check_timing(events)
  check_causal(events)
  if "--live" in sys.argv:
    check_live()


if __name__ == "__main__":
  main()
