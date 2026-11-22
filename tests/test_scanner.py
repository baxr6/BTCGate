"""coin scanner: labels, approaching, size / shape, only-new, regex blacklist, recovery blocks, wording
(python -m tests.test_scanner)"""

import numpy as np
import pandas as pd

from btcgate import scanner as S


def check_labels():
  assert S.btcgate_scan_labels(0.40, 0.10, 0.80, False) == ["PUMP"]  # one spike is not repeated as a 7 day pump
  assert S.btcgate_scan_labels(0.10, 0.60, 0.55, True) == ["VOLATILE", "SLOW_PUMP", "APPROACHING"]
  assert S.btcgate_scan_labels(-0.05, 0.10, -0.25, False) == ["SLOW_BLEED"]
  assert S.btcgate_scan_labels(0.349, 0.549, 0.499, False) == []
  print("[labels] their thresholds, SLOW_PUMP not repeated after a PUMP")


def check_approaching():
  assert S.btcgate_scan_approaching(rank=130, rank_before=160, cutoff=100, listed=False)
  assert not S.btcgate_scan_approaching(rank=130, rank_before=145, cutoff=100, listed=False)  # not climbing fast
  assert not S.btcgate_scan_approaching(rank=170, rank_before=220, cutoff=100, listed=False)  # too far below the list
  assert not S.btcgate_scan_approaching(rank=90, rank_before=150, cutoff=100, listed=True)  # already in it
  assert not S.btcgate_scan_approaching(rank=130, rank_before=None, cutoff=100, listed=False)  # no history yet
  assert not S.btcgate_scan_approaching(rank=130, rank_before=160, cutoff=100, listed=False, vol=0.2e6, cutoff_vol=1e6)  # $0 ticker
  assert S.btcgate_scan_approaching(rank=130, rank_before=160, cutoff=100, listed=False, vol=0.6e6, cutoff_vol=1e6)
  ranks = list(range(1, 150)) + [463]  # 03/10: one whitelisted pair with a broken ticker volume
  assert S.btcgate_scan_cutoff(ranks, 829) == 143 and S.btcgate_scan_cutoff([], 829) == 829
  print("[approaching] near your pairlist's last rank, climbing 20+ places, real volume; one stray pair can't stretch the rank")


def check_size_shape():
  rng = np.random.default_rng(1)
  base = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 400))))
  steady = pd.concat([base, pd.Series(base.iloc[-1] * np.cumprod(np.full(7, 1.06)))], ignore_index=True)
  pct, efficiency = S.btcgate_scan_size_shape(steady)
  assert pct > 0.95 and efficiency > 0.99, (pct, efficiency)
  spike = pd.concat([base, pd.Series(base.iloc[-1] * np.array([1.5, 1.2, 1.5, 1.25, 1.45, 1.3, 1.4]))], ignore_index=True)
  pct, efficiency = S.btcgate_scan_size_shape(spike)
  assert efficiency < S.CHOPPY, efficiency
  assert np.isnan(S.btcgate_scan_size_shape(base.iloc[:50])[0])  # under 90 days of history: no percentile
  assert "steady" in S.btcgate_scan_shape_text(0.98, 0.9) and "top 2 %" in S.btcgate_scan_shape_text(0.98, 0.9)
  print("[size / shape] own-history percentile, efficiency ratio of daily steps")


def check_new():
  now = pd.Timestamp("2026-10-02 10:00", tz="UTC")
  seen = {("QNT", "PUMP"): now - pd.Timedelta(hours=3), ("ARK", "SLOW_PUMP"): now - pd.Timedelta(hours=30)}
  got = S.btcgate_scan_new({"QNT": ["PUMP", "VOLATILE"], "ARK": ["SLOW_PUMP"], "SOL": ["SLOW_BLEED"]}, seen, now)
  assert got == {"QNT": ["VOLATILE"], "ARK": ["SLOW_PUMP"], "SOL": ["SLOW_BLEED"]}, got
  print("[only new] a coin / label is posted at most once per 24 h")


def check_blacklist():
  pats = ["(BNB|USDC|TUSD)/.*", ".*(_PREMIUM|BEAR|BULL|UP|DOWN|HALF|HEDGE|[1235][SL])/.*", "QNT/USDT:USDT", "bad[regex"]
  assert S.btcgate_blacklisted("BNB/USDT:USDT", pats) and S.btcgate_blacklisted("QNT/USDT:USDT", pats)
  assert S.btcgate_blacklisted("ETHBULL/USDT", pats) and not S.btcgate_blacklisted("BNBX/USDT:USDT", pats)
  assert not S.btcgate_blacklisted("SOL/USDT:USDT", pats)
  assert S.STRUCTURAL.match("USDE") and S.STRUCTURAL.match("PAXG") and not S.STRUCTURAL.match("SOL")
  print("[blacklist] regex patterns matched on the whole pair like freqtrade, a broken pattern ignored")


def check_recovery():
  rng = np.random.default_rng(2)
  hourly = pd.DataFrame({"date": np.arange(300), "close": 10 * np.exp(np.cumsum(rng.normal(0, 0.01, 300)))})
  daily = pd.DataFrame({"date": np.arange(260), "close": 10 * np.exp(np.cumsum(rng.normal(0, 0.03, 260)))})
  for frame in (hourly, daily):
    frame["open"], frame["high"], frame["low"] = frame["close"].shift(1).bfill(), frame["close"] * 1.01, frame["close"] * 0.99
  checks = S.btcgate_recovery_checks(hourly, daily)
  assert len(checks) == 8 and all(isinstance(value, bool) for value in checks.values()) and set(checks) == set(S.CHECK_NAMES)
  passing = dict.fromkeys(checks, True)
  text = S.btcgate_recovery_text("ORDI", 3.2e6, 0.123, -0.05, passing)
  assert "<b>ORDI</b> — ✅ could come off (8/8 checks)" in text and "$3.2M vol (24h)" in text and "7d +12.3 % · 30d -5.0 %" in text and "❌" not in text
  text = S.btcgate_recovery_text("STX", 1e6, float("nan"), float("nan"), {**passing, "dd60_lt_40": False, "green_ge_4of7": False})
  assert "🟡 close, needs review (6/8 checks)" in text and "❌ less than 40 % under its 60 day high" in text and text.count("❌") == 2 and "📈" not in text
  assert S.btcgate_recovery_text("X", 1e6, 0, 0, {**passing, "dd60_lt_40": False, "green_ge_4of7": False, "r24_m5_p15": False}) == ""
  blacklist = ["(LSK|STX)/.*", ".*STOCK/.*", "(" + "|".join(f"C{i}" for i in range(30)) + "|AMC)/.*", "(USDC|DAI)/.*", "BAD[/.*"]
  assert S.btcgate_blacklist_reviewable("LSK/USDT:USDT", blacklist) and not S.btcgate_blacklist_reviewable("CATSTOCK/USDT:USDT", blacklist)
  assert not S.btcgate_blacklist_reviewable("AMC/USDT:USDT", blacklist) and not S.btcgate_blacklist_reviewable("BTC/USDT:USDT", blacklist)
  assert S.btcgate_blacklist_reviewable("USDC/USDT:USDT", blacklist)  # a short named list is targeted; STRUCTURAL drops stablecoins later
  print("[recovery] only 8/8 (could come off) or 6-7/8 (review), failed checks named, checks on closed candles")


def check_wording():
  saved = dict(S.EVIDENCE)
  S.EVIDENCE["PUMP"] = None
  assert S.btcgate_scan_reason("PUMP", 0.4, 0.1, 0.5, 50, 100) == "+40.0 % in 24h"
  S.EVIDENCE["PUMP"] = ("next 7 days +2.1 % vs market", "passes classic, Holm; replicates")
  reason = S.btcgate_scan_reason("PUMP", 0.4, 0.1, 0.5, 50, 100)
  assert "+40.0 % in 24h" in reason and "replicates" in reason and "dump" not in reason
  S.EVIDENCE.update(saved)
  row = {"coin": "QNT", "labels": ["PUMP"], "vol": 5e8, "rank": 3, "listed": True, "reasons": [reason], "extras": ["", "x"]}
  txt = S.btcgate_scan_text([row], pd.Timestamp("2026-10-02", tz="UTC"))
  assert "only new coins" in txt and "IN YOUR PAIRLIST" in txt and "↳ x" in txt and txt.count("↳") == 3 and S.NO_EFFECT not in txt
  assert "69 % fell over the next week (avg -21 %), 31 % rose (avg +42 %)" in txt and S.btcgate_scan_history("NONE") == ""
  assert S.NO_EFFECT in S.btcgate_scan_text([{**row, "labels": ["NONE"], "reasons": ["y"]}], pd.Timestamp("2026-10-02", tz="UTC"))
  known = S.btcgate_scan_known(0.41, "catchup", "absorb")
  assert known[0].startswith("⚡ big-move risk 41 %") and "leans up" in known[1] and "absorb (information only" in known[2] and "%" not in known[1] + known[2]
  assert S.btcgate_scan_known(float("nan"), "", "") == []
  txt = S.btcgate_scan_text([{**row, "known": known}], pd.Timestamp("2026-10-02", tz="UTC"))
  assert S.NO_EFFECT not in txt and "🟢 leans up" in txt and txt.count("↳") == 6
  print("[wording] measured effect, tested layers, or 'no reliable follow-through' only when nothing is known")


def check_engine_rows():
  from btcgate.engine import BTCGateEngine

  rng = np.random.default_rng(3)
  cols = ["date", "open", "high", "low", "close", "volume"]

  def candles(count, step):
    closes = 10 * np.exp(np.cumsum(rng.normal(0.001, 0.01, count)))
    return [[i * step, close, close * 1.01, close * 0.99, close, 1.0] for i, close in enumerate(closes)]

  class Feed:
    stake = "USDT"

    def __init__(self, pairlist=None):
      self._pairlist = pairlist

    def whitelist(self):
      return ["AAA/USDT:USDT", "BBB/USDT:USDT"]

    def blacklist(self):
      return ["(LSK|STX)/.*"]

    def tickers(self):
      volumes = {"AAA/USDT:USDT": 9e7, "BBB/USDT:USDT": 5e7, "LSK/USDT:USDT": 8e7, "STX/USDT:USDT": 1e3}
      return {pair: {"quoteVolume": volume, "last": 1.0, "low": 0.9, "high": 1.6, "percentage": 40.0} for pair, volume in volumes.items()}

    def fetch_ohlcv(self, pair, tf, limit):
      return candles(limit, 3600_000 if tf == "1h" else 86_400_000)

    def analyzed(self, pair):
      return None

  engine = object.__new__(BTCGateEngine)
  engine.feed, engine._ann_locked, engine._ann_events, engine._scan_ranks = Feed(), {}, None, []
  floor, rows = engine.btcgate_recovery_rows()
  assert floor == 5e7 and [row["coin"] for row in rows] == ["LSK"] and len(rows[0]["checks"]) == 8  # STX under the floor
  assert rows[0]["passed"] == sum(rows[0]["checks"].values())
  text = engine.btcgate_recovery()
  line = S.btcgate_recovery_text("LSK", 8e7, rows[0]["r7"], rows[0]["r30"], rows[0]["checks"])
  assert (line in text) if line else text == ""  # the message is built from the same rows
  # "your pairlist" from the feed when it has one: BBB alone sets the floor, so LSK (8e7) still clears it
  engine.feed = Feed()
  engine.feed.pairlist = lambda: ["AAA/USDT:USDT"]
  floor, rows = engine.btcgate_recovery_rows()
  assert floor == 9e7 and rows == []  # LSK is now under the floor
  engine.feed.book_report = lambda: "books from the host"
  assert engine.btcgate_command("/book") == "books from the host"
  print("[engine rows] scan / recovery as rows, the message from the same rows; pairlist and /book from the host when given")


def main():
  check_labels()
  check_approaching()
  check_size_shape()
  check_new()
  check_blacklist()
  check_recovery()
  check_wording()
  check_engine_rows()
  check_buyback()


def check_buyback():
  """sub-protocols add up per token, the biggest coingecko coin gives the market cap, small yields and unknowns show nothing"""
  from btcgate import btcgate_buyback_parse, btcgate_buyback_text

  entries = [
    {"defillamaId": "1", "name": "Perps", "total30d": 60e6},
    {"defillamaId": "2", "name": "Spot", "total30d": 3e6},
    {"defillamaId": "3", "name": "Oracle staking", "total30d": 0.3e6},
    {"defillamaId": "chain#x", "name": "Chain", "total30d": 9e6},
    {"defillamaId": "4", "name": "No coin", "total30d": 5e6},
  ]
  protocols = [{"id": "1", "symbol": "HYPE"}, {"id": "2", "symbol": "HYPE"}, {"id": "3", "symbol": "LINK"}, {"id": "4", "symbol": "-"}]
  markets = [{"symbol": "hype", "market_cap": 1e6}, {"symbol": "hype", "market_cap": 20e9}, {"symbol": "link", "market_cap": 10e9}]
  parsed = btcgate_buyback_parse(entries, protocols, markets)
  assert parsed.coin.tolist() == ["HYPE", "LINK"], parsed
  assert abs(parsed.per_day.iloc[0] - 2.1e6) < 1 and parsed.mcap.iloc[0] == 20e9
  assert abs(parsed.pct.iloc[0] - 100 * 365 * 2.1e6 / 20e9) < 1e-9 and parsed.src.iloc[0] == "Perps, Spot"
  assert btcgate_buyback_text("HYPE", parsed).startswith("💸 hands 3.8 %/yr of its market cap to holders ($2.10M/day")
  assert btcgate_buyback_text("LINK", parsed) == "" and btcgate_buyback_text("BTC", parsed) == ""
  print("[scanner] buyback: sub-protocols summed, largest market cap, under 1 %/yr hidden")


if __name__ == "__main__":
  main()
