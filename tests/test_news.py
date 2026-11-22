"""exploit news + exchange warning flags: rss parsing, coin matching, flag snapshots, information only (never a lock)
(python -m tests.test_news)"""

import tempfile

import pandas as pd

from btcgate import announcements as A
from btcgate import news as N

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>NEAR Intents hit by $3.8 million exploit as crypto's rough year of hacks continues</title>
<link>https://x/near</link><pubDate>Thu, 01 Oct 2026 14:18:14 +0000</pubDate></item>
<item><title>Bitcoin hits near-record high as ETF inflows grow</title>
<link>https://x/btc</link><pubDate>Thu, 01 Oct 2026 15:00:00 +0000</pubDate></item>
<item><title>Base network outage: Ref Finance drained in attack</title>
<link>https://x/ref</link><pubDate>Thu, 01 Oct 2026 16:00:00 +0000</pubDate></item>
<item><title>No date here, hacked</title><link>https://x/nodate</link></item>
</channel></rss>"""
SYMBOLS = {"NEAR", "REF", "BTC", "ETH", "ZEC", "ONE"}
NAMES = {"Near": "NEAR", "Ref Finance": "REF", "Base": "ETH", "Bitcoin": "BTC", "Harmony": "ONE"}


def check_news():
  items = N.btcgate_news_parse(RSS, "coindesk")
  assert len(items) == 3 and items[0]["t"] == int(pd.Timestamp("2026-10-01 14:18:14", tz="UTC").value // 10**6)
  assert N.btcgate_news_coins(items[0]["title"], SYMBOLS, NAMES) == ["NEAR"]  # capitals: the ticker and the chain name
  assert N.btcgate_news_coins(items[1]["title"], SYMBOLS, NAMES) == []  # "near-record", Bitcoin (big chain, BTC skipped)
  assert N.btcgate_news_coins(items[2]["title"], SYMBOLS, NAMES) == ["REF"]  # protocol name; "Base" is a big chain
  assert N.btcgate_news_coins("Harmony bridge hacked", SYMBOLS, NAMES) == []  # ordinary word in normal case
  names2 = {"NEAR Intents": "NEAR", **NAMES}
  assert N.btcgate_news_coins("Near Intents Hacked for $3.8M", SYMBOLS, names2) == ["NEAR"]  # title-case headline
  assert N.btcgate_news_coins("Bitget Hacker Turns After Near Rejects $50M", SYMBOLS, names2) == []  # lone "Near" stays capitals-only
  rows = N.btcgate_news_rows(items, SYMBOLS, NAMES)
  assert [row["title"].split("|")[0] for row in rows] == ["NEAR", "REF"]  # the bitcoin headline has no exploit word
  print("[news] rss parsed, coins matched by ticker / chain / protocol name, ordinary words and big chains skipped: ok")


def check_flags():
  canned = {
    "spot": {"result": {"list": [{"baseCoin": "SCOR", "quoteCoin": "USDT", "stTag": "1"}, {"baseCoin": "BTC", "quoteCoin": "USDT", "stTag": "0"}]}},
    "linear": {"result": {"list": [{"baseCoin": "AGI", "contractType": "LinearPerpetual", "deliveryTime": "1791446400000"},
                                   {"baseCoin": "BTC", "contractType": "LinearPerpetual", "deliveryTime": "0"}]}},
    "mexc": {"symbols": [{"baseAsset": "XYM", "quoteAsset": "USDT", "st": True}, {"baseAsset": "BTC", "quoteAsset": "USDT", "st": False}]},
  }
  real = A.btcgate_ann_get
  A.btcgate_ann_get = lambda url, timeout=20: canned["spot" if "category=spot" in url else "linear" if "linear" in url else "mexc"]
  try:
    rows = A.btcgate_ann_fetch_flags("bybit_st", True) + A.btcgate_ann_fetch_flags("bybit_perp_delist", False) + A.btcgate_ann_fetch_flags("mexc_st", False)
  finally:
    A.btcgate_ann_get = real
  assert [row["id"] for row in rows] == ["SCOR|st", "AGI|1791446400000", "XYM|st"]
  assert "already flagged when recording started" in rows[0]["title"] and "already" not in rows[2]["title"]
  news = N.btcgate_news_rows(N.btcgate_news_parse(RSS, "coindesk"), SYMBOLS, NAMES)
  events = A.btcgate_ann_parse(rows + news)
  assert set(zip(events["coin"], events["kind"])) == {("SCOR", "venue_st"), ("AGI", "venue_perp"), ("XYM", "venue_st"),
                                               ("NEAR", "exploit_news"), ("REF", "exploit_news")}
  assert A.btcgate_ann_locks(events) == {}  # information only: nothing here can lock a coin
  assert "venue_st" not in A.LOCK_KINDS.values() and "exploit_news" not in A.LOCK_KINDS.values()
  with tempfile.TemporaryDirectory() as tmp_dir:  # archived once: the second poll adds nothing
    db = f"{tmp_dir}/t.sqlite"
    assert A.btcgate_ann_archive(db, rows) == 3 and A.btcgate_ann_archive(db, rows) == 0
  print("[flags] bybit ST / perp delivery / mexc ST from instrument lists, coin from the api, no locks: ok")


def main():
  check_news()
  check_flags()


if __name__ == "__main__":
  main()
