"""book concentration: research parity, effective bets bounds, long / short, api trades, wording, alert
(python -m tests.test_book)"""

import numpy as np
import pandas as pd

from btcgate import book as B


def closes(n_hours=800, n_pairs=5, rho=0.6, seed=1):
  rng = np.random.default_rng(seed)
  common = rng.normal(0, 0.01, n_hours)
  returns = np.sqrt(rho) * common[:, None] + np.sqrt(1 - rho) * rng.normal(0, 0.01, (n_hours, n_pairs))
  idx = pd.date_range("2025-01-01", periods=n_hours, freq="h", tz="UTC")
  return pd.DataFrame(100 * np.exp(np.cumsum(returns, 0)), index=idx, columns=[f"C{i}/USDT:USDT" for i in range(n_pairs)])


def check_parity():
  prices = closes(); pos = pd.Series([100.0, -50, 80, 120, -30], index=prices.columns)
  stats = B.btcgate_book_stats(pos, prices)
  returns = np.log(prices).diff().tail(720).dropna().to_numpy()  # validate_v3.py maths
  cov = np.cov(returns.T) * 24; weights = pos.to_numpy(); abs_weights = np.abs(weights); vols = np.sqrt(np.diag(cov))
  assert np.isclose(stats["sd"], np.sqrt(weights @ cov @ weights)) and np.isclose(stats["naive_sd"], np.sqrt(((weights * vols) ** 2).sum()))
  assert np.isclose(stats["eff"], (abs_weights @ vols) ** 2 / (abs_weights @ cov @ abs_weights)) and np.isclose(sum(stats["risk_share"].values()), 1)
  print("[parity] swing, naive swing and effective bets match the validated research code")


def check_bounds():
  pos = pd.Series(100.0, index=closes().columns)
  same = B.btcgate_book_stats(pos, closes(rho=0.999))["eff"]
  apart = B.btcgate_book_stats(pos, closes(rho=0.0))["eff"]
  assert 0.99 <= same < 1.1 and 4.0 < apart <= 5.0
  mixed = B.btcgate_book_stats(pos * np.array([1, -1, 1, -1, 1]), closes(rho=0.9))
  assert mixed["eff"] <= 5 and mixed["sd"] < mixed["naive_sd"]  # offsetting legs: fewer bets never above the count
  print("[bounds] 5 copies of one move = 1 bet, 5 unrelated = ~5, long/short offsets lower the swing, never > trades")


def check_positions():
  trades = [{"pair": "A/USDT:USDT", "amount": 2, "current_rate": 10, "is_short": False},
            {"pair": "B/USDT:USDT", "stake_amount": 20, "leverage": 3, "is_short": True},
            {"pair": "A/USDT:USDT", "amount": 1, "open_rate": 10, "is_short": False}]
  pos = B.btcgate_book_positions(trades)
  assert pos["A/USDT:USDT"] == 30 and pos["B/USDT:USDT"] == -60
  prices = closes(n_pairs=2); prices.columns = ["A/USDT:USDT", "B/USDT:USDT"]
  short = prices.copy(); short.iloc[:-300, 1] = np.nan  # B listed recently
  stats = B.btcgate_book_stats(pos, short)
  assert stats["unmeasured"] == ["B/USDT:USDT"] and stats["measured"] == 1 and stats["short"] == 60
  print("[positions] notional from amount x rate (stake x leverage fallback), shorts negative, short history unmeasured")


def check_wording_alert():
  prices = closes(); pos = pd.Series(1000.0, index=prices.columns)
  stats = B.btcgate_book_stats(pos, prices); txt = B.btcgate_book_text("live", stats)
  assert "independent bets" in txt and "bad day" in txt and "most of the risk" in txt
  assert B.btcgate_book_text("x", {"n": 0}) == "<b>x</b>: no open trades"
  assert "short $0)" in txt and "$-0" not in txt  # no shorts: no negative zero
  assert stats["stress"][0.15] == -0.15 * 5000 and "whole market falls together: 10 % -$500, 15 % -$750" in txt
  hedged = B.btcgate_book_stats(pd.Series([1000.0, -1500.0], index=prices.columns[:2]), prices)
  assert hedged["stress_side"] == "rises" and hedged["stress"][0.10] == -50.0  # net short 500: a 10 % rally costs 50
  assert B.btcgate_book_alert(stats, max_usd=1, min_bets=0) and not B.btcgate_book_alert(stats, max_usd=0, min_bets=0)
  assert "behave like" in B.btcgate_book_alert({**stats, "n": 6}, 0, min_bets=stats["eff"] + 1)
  assert not B.btcgate_book_alert({**stats, "n": 5}, 0, min_bets=stats["eff"] + 1)  # under 6 trades: no crowding alert
  print("[wording / alert] plain lines, alert only above your swing limit or 6+ trades under your bet count")


class FakeTrade:
  def __init__(self, pair, amount, is_short=False):
    self.pair, self.amount, self.open_rate, self.is_short, self.stake_amount, self.leverage = pair, amount, 1.0, is_short, 10, 1


class FakeFeed:
  def __init__(self, prices):
    self.px = prices

  def candles(self, pair, timeframe):
    return self.px[[pair]].rename(columns={pair: "close"}).rename_axis("date").reset_index()


def check_own_book():
  prices = closes(n_pairs=3); trades = [FakeTrade(prices.columns[0], 2), FakeTrade(prices.columns[1], 1, True), FakeTrade(prices.columns[0], 1)]
  got = B.btcgate_book_closes(FakeFeed(prices), [trade.pair for trade in trades], {})
  now = prices.index[700]
  stats = B.btcgate_book_own(trades, got, now)
  pos = pd.Series({prices.columns[0]: 3 * prices.iloc[700, 0], prices.columns[1]: -prices.iloc[700, 1]})
  ref = B.btcgate_book_stats(pos, prices[prices.index <= now])
  assert np.isclose(stats["sd"], ref["sd"]) and np.isclose(stats["eff"], ref["eff"]) and stats["n"] == 2
  assert B.btcgate_book_own(B.btcgate_book_trades(trades), got, now)["sd"] == stats["sd"]  # thread snapshot rows = same
  print("[own book] a strategy's open trades priced at the last close up to now (no later candle), snapshot rows equal")


def check_login():
  import json, tempfile
  from pathlib import Path
  folder = Path(tempfile.mkdtemp())
  (folder / "bot.json").write_text(json.dumps({"bot_name": "x", "add_config_files": ["bot_secret.json"]}))
  (folder / "bot_secret.json").write_text(json.dumps({"api_server": {"enabled": True, "listen_port": 8080, "username": "u", "password": "p"}}))
  assert B.btcgate_book_login({"config": "bot.json", "host": "live_bot"}, str(folder)) == ("http://live_bot:8080", "u", "p")
  assert B.btcgate_book_login({"url": "http://h:1", "user": "a", "password": "b"}, str(folder)) == ("http://h:1", "a", "b")
  assert B.btcgate_book_login({"config": "bot.json", "host": "c", "password": "env"}, str(folder)) == ("http://c:8080", "u", "env")
  (folder / "off.json").write_text(json.dumps({"api_server": {"enabled": False}}))
  try:
    B.btcgate_book_login({"config": "off.json", "host": "h"}, str(folder)); raise AssertionError("api off must raise")
  except ValueError:
    pass
  print("[login] api login read from the bot's own config incl. add_config_files, or given directly")


def main():
  check_parity()
  check_bounds()
  check_positions()
  check_wording_alert()
  check_own_book()
  check_login()


if __name__ == "__main__":
  main()
