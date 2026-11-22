"""book concentration: how many independent bets a bot's open trades are, and how far the book is likely to swing in
24 h. Information only: never trades, blocks or resizes. A strategy that loads btcgate measures its own open trades
(btcgate_book_own); bots that don't load it can be read through their REST api (btcgate_book_fetch).
Validated (lab book/prereg_v3.md, random books of 2-12 coins, 2021-25 binance perps, both eras t >= 2): the 30 day
hourly covariance forecast is calibrated (realized / predicted variance 0.8-1.0), counting trades as independent
understates the swing up to 6.7x; 12 long alts behave like 1.7-2.0 bets."""

from __future__ import annotations

import base64
import html
import json
import urllib.request

import numpy as np
import pandas as pd

HOURS = 720  # trailing 30 days of hourly returns
MIN_HOURS = 600  # a coin with less history is left out of the maths (listed, not measured)
Z_BAD_DAY = 0.97  # one day in six: about 1 standard deviation down
STRESS = (0.10, 0.15)  # every coin moving together this far (exchange portfolio-margin stress sizes)


def btcgate_book_fetch(url: str, user: str, password: str, timeout: float = 10) -> list[dict]:
  """open trades from a freqtrade bot's REST api (read only: GET /api/v1/status, http basic auth)"""
  req = urllib.request.Request(url.rstrip("/") + "/api/v1/status")
  req.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode())
  with urllib.request.urlopen(req, timeout=timeout) as response:
    return json.loads(response.read())


def btcgate_book_login(bot: dict, user_data: str) -> tuple[str, str, str]:
  """(url, user, password) for a bot entry: {"config": file or list, "host": container name} reads api_server from the
  bot's own config files the way freqtrade loads them (add_config_files followed), so its login is kept in one place;
  "user" / "password" / "port" in the entry override the config (logins set by environment variable);
  {"url", "user", "password"} is used as given"""
  if bot.get("config"):
    from pathlib import Path

    from freqtrade.configuration.load_config import load_from_files

    files = bot["config"] if isinstance(bot["config"], list) else [bot["config"]]
    api = load_from_files(files, Path(user_data)).get("api_server", {})
    if not api.get("enabled"):
      raise ValueError("api_server not enabled in that config")
    # a login set by environment variable (FREQTRADE__API_SERVER__PASSWORD) isn't in the files: give it in the entry
    return (f"http://{bot['host']}:{bot.get('port') or api.get('listen_port', 8080)}", bot.get("user") or api.get("username", ""),
            bot.get("password") or api.get("password", ""))
  return bot["url"], bot.get("user", ""), bot.get("password", "")


def btcgate_book_trades(trades) -> list[dict]:
  """freqtrade Trade objects (Trade.get_open_trades()) -> the api's trade fields this module reads"""
  return [dict(trade) if isinstance(trade, dict) else {"pair": trade.pair, "amount": trade.amount, "open_rate": trade.open_rate,
          "is_short": trade.is_short, "stake_amount": trade.stake_amount, "leverage": trade.leverage} for trade in trades]


def btcgate_book_positions(trades: list[dict]) -> pd.Series:
  """api trades -> signed notional per pair in USD (short negative). notional = amount x current rate, falling back
  to stake x leverage"""
  out: dict[str, float] = {}
  for trade in trades:
    rate, amount = trade.get("current_rate") or trade.get("open_rate"), trade.get("amount")
    notional = amount * rate if amount and rate else (trade.get("stake_amount") or 0) * (trade.get("leverage") or 1)
    out[trade["pair"]] = out.get(trade["pair"], 0.0) + notional * (-1 if trade.get("is_short") else 1)
  positions = pd.Series(out, dtype=float)
  return positions[positions != 0]


def btcgate_book_stats(pos: pd.Series, closes: pd.DataFrame) -> dict:
  """signed notional per pair + hourly closes (columns = pairs) -> effective bets, 24 h swing (1 sd, USD), the naive
  independent swing, long / short / gross exposure and each pair's share of the risk. Same maths as the validation"""
  returns = np.log(closes[[pair for pair in pos.index if pair in closes]]).diff().tail(HOURS)
  returns = returns.loc[:, returns.notna().sum() >= MIN_HOURS].dropna()
  used = list(returns.columns)
  out = {"n": len(pos), "measured": len(used), "unmeasured": [pair for pair in pos.index if pair not in used],
         "long": float(pos[pos > 0].sum()), "short": float(abs(pos[pos < 0].sum())), "gross": float(pos.abs().sum())}
  net = out["long"] - out["short"]  # crash days: coins move together, so only the net side counts (all trades, measured or not)
  out["stress"] = {move: -abs(net) * move for move in STRESS}
  out["stress_side"] = "falls" if net >= 0 else "rises"
  if len(used) < 1 or len(returns) < MIN_HOURS:
    return {**out, "eff": np.nan, "sd": np.nan, "naive_sd": np.nan, "risk_share": {}}
  weights = pos[used].to_numpy()
  cov = np.atleast_2d(np.cov(returns.to_numpy().T)) * 24
  abs_weights, vols = np.abs(weights), np.sqrt(np.diag(cov))
  var = float(weights @ cov @ weights)
  share = weights * (cov @ weights) / var if var > 0 else np.zeros(len(weights))
  return {**out, "eff": float((abs_weights @ vols) ** 2 / (abs_weights @ cov @ abs_weights)), "sd": float(np.sqrt(var)),
          "naive_sd": float(np.sqrt(((weights * vols) ** 2).sum())), "risk_share": dict(zip(used, share.tolist()))}


def btcgate_book_closes(feed, pairs: list[str], cache: dict | None = None) -> pd.DataFrame:
  """hourly closes for the pairs: the bot's own 1h candles when it keeps them (backtests: the loaded history), else
  ~31 days fetched from its exchange (live / dry run), cached for the hour in `cache`. The forming candle is dropped"""
  cache = cache if cache is not None else {}
  hour = pd.Timestamp.now(tz="UTC").floor("h")
  if cache.get("_hour") != hour:
    cache.clear()
    cache["_hour"] = hour
  for pair in pairs:
    if pair in cache:
      continue
    try:
      df = feed.candles(pair, "1h")
      if df is not None and len(df) >= MIN_HOURS:
        cache[pair] = df.set_index("date")["close"]
        continue
      rows = feed.fetch_ohlcv(pair, "1h", limit=750)
      cache[pair] = pd.Series([row[4] for row in rows], index=pd.to_datetime([row[0] for row in rows], unit="ms", utc=True))[:-1]
    except Exception:  # noqa: BLE001  a coin with no candles is listed as not measured
      cache[pair] = pd.Series(dtype=float)
  return pd.DataFrame({pair: cache[pair] for pair in pairs})


def btcgate_book_own(trades, closes: pd.DataFrame, now: pd.Timestamp | None = None) -> dict:
  """a strategy's own book: open Trade objects (or btcgate_book_trades rows) + hourly closes (columns = pairs). Notional at the last close up to
  `now` (backtests pass the candle time, so nothing after it is used)"""
  if now is not None:
    closes = closes[closes.index <= now]
  rows = btcgate_book_trades(trades)
  for row in rows:
    last = closes[row["pair"]].dropna() if row["pair"] in closes else pd.Series(dtype=float)
    row["current_rate"] = float(last.iloc[-1]) if len(last) else None
  return btcgate_book_stats(btcgate_book_positions(rows), closes)


def btcgate_book_text(name: str, st: dict) -> str:
  """one bot's book in plain words"""
  head = f"<b>{html.escape(name)}</b>: "
  if not st["n"]:
    return head + "no open trades"
  sides = f"{st['n']} open (long ${st['long']:,.0f}, short ${st['short']:,.0f})"
  if not np.isfinite(st["eff"]):
    return head + sides + "\n  not enough price history to measure"
  lines = [head + sides,
           f"  behaves like {st['eff']:.1f} independent bets",
           f"  likely 24h swing ±${st['sd']:,.0f} ({st['sd'] / st['gross'] * 100:.1f} % of exposure); "
           f"a bad day (1 in 6) -${st['sd'] * Z_BAD_DAY:,.0f}",
           f"  counting trades as independent would say ±${st['naive_sd']:,.0f}",
           "  if the whole market " + st["stress_side"] + " together: " + ", ".join(
             f"{move * 100:.0f} % -${-value:,.0f}" for move, value in st["stress"].items())]
  top = sorted(st["risk_share"].items(), key=lambda item: -item[1])[:3]
  if len(st["risk_share"]) > 3:
    lines.append("  most of the risk: " + ", ".join(f"{html.escape(pair.split('/')[0])} {value * 100:.0f} %" for pair, value in top))
  if st["unmeasured"]:
    lines.append("  not measured (short history): " + ", ".join(html.escape(pair.split("/")[0]) for pair in st["unmeasured"]))
  return "\n".join(lines)


def btcgate_book_alert(st: dict, max_usd: float, min_bets: float, min_trades: int = 6) -> str:
  """'' or why this book needs a look: likely swing above max_usd, or min_trades+ open behaving like < min_bets"""
  why = []
  if max_usd and np.isfinite(st.get("sd", np.nan)) and st["sd"] > max_usd:
    why.append(f"likely 24h swing ±${st['sd']:,.0f} is above your ${max_usd:,.0f}")
  if min_bets and st["n"] >= min_trades and np.isfinite(st.get("eff", np.nan)) and st["eff"] < min_bets:
    why.append(f"{st['n']} trades behave like {st['eff']:.1f} bets")
  return "; ".join(why)
