"""your own trade calls, scored like any BTCGate signal and against random entries on the same coin and day.
/call COIN long|short [entry] [stop X] [target Y] [#tag note]. A call without an entry is at the market price; with one
it waits up to `pending_hours` for price to touch it. Stop and target are optional: without them a call is scored on its
return after `expire_hours`. Both hit in one candle counts as the stop (conservative)."""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

H1, H4 = 12, 48  # 5m bars


def btcgate_call_parse(text: str) -> dict | str:
  """'/call QNT short 302 stop 310 target 280 #ceiling rising lows' -> dict, or an error message"""
  body = re.sub(r"^\s*/call\s*", "", text, flags=re.I)
  note = ""
  if "#" in body:
    body, note = body[: body.index("#")], body[body.index("#") :].strip()
  tok = body.split()
  if len(tok) < 2 or tok[1].lower() not in ("long", "short"):
    return "usage: /call COIN long|short [entry] [stop X] [target Y] [#tag note]"
  out = {"coin": re.sub(r"(USDT|/.*)$", "", tok[0].upper()), "side": tok[1].lower(), "entry": None, "stop": None,
         "target": None, "note": note}
  rest, i = tok[2:], 0
  try:
    if rest and re.fullmatch(r"[0-9.]+", rest[0]):
      out["entry"], i = float(rest[0]), 1
    while i < len(rest):
      key = rest[i].lower()
      if key not in ("stop", "target") or i + 1 >= len(rest):
        return f"didn't understand '{rest[i]}'. usage: /call COIN long|short [entry] [stop X] [target Y] [#tag note]"
      out[key], i = float(rest[i + 1]), i + 2
  except ValueError:
    return "prices must be numbers, e.g. /call QNT short 302 stop 310 target 280"
  return out


def btcgate_call_check(side: str, entry: float, stop: float | None, target: float | None) -> str | None:
  """None when the levels make sense for the side, else what is wrong"""
  sign = 1 if side == "long" else -1
  if stop is not None and sign * (entry - stop) <= 0:
    return f"stop {stop:g} is on the wrong side of entry {entry:g} for a {side}"
  if target is not None and sign * (target - entry) <= 0:
    return f"target {target:g} is on the wrong side of entry {entry:g} for a {side}"
  return None


def btcgate_call_activate(bars: pd.DataFrame, made: pd.Timestamp, entry: float, limit: bool, pending_hours: float):
  """index of the bar the call starts in (market: the first bar after the call; limit: the first bar that trades
  through the entry within pending_hours), or None (not yet / missed)"""
  after = bars.index[bars["date"] > made.floor("5min")]
  if not len(after):
    return None
  if not limit:
    return int(after[0])
  window = bars.loc[after]
  window = window[window["date"] <= made + pd.Timedelta(hours=pending_hours)]
  touched = window[(window["low"] <= entry) & (window["high"] >= entry)]
  return int(touched.index[0]) if len(touched) else None


def btcgate_call_outcome(bars: pd.DataFrame, start: int, side: str, entry: float, stop: float | None,
                         target: float | None, horizon: int) -> dict | None:
  """walk the bars from `start`: stop / target / time-out. None while the horizon has not passed and nothing hit"""
  sign = 1 if side == "long" else -1
  seg = bars.iloc[start : start + horizon]
  high, low, close = seg["high"].to_numpy(float), seg["low"].to_numpy(float), seg["close"].to_numpy(float)
  hit_stop = (low <= stop) if (stop is not None and sign > 0) else (high >= stop) if stop is not None else np.zeros(len(seg), bool)
  hit_tgt = (high >= target) if (target is not None and sign > 0) else (low <= target) if target is not None else np.zeros(len(seg), bool)
  first_stop = int(np.argmax(hit_stop)) if hit_stop.any() else None
  first_tgt = int(np.argmax(hit_tgt)) if hit_tgt.any() else None
  if first_stop is not None and (first_tgt is None or first_stop <= first_tgt):
    end, outcome, exit_px = first_stop, "stop", stop
  elif first_tgt is not None:
    end, outcome, exit_px = first_tgt, "target", target
  elif len(seg) >= horizon:
    end, outcome, exit_px = len(seg) - 1, "time", close[-1]
  else:
    return None
  ret = sign * (exit_px / entry - 1)
  fav = (high[: end + 1].max() / entry - 1) if sign > 0 else (1 - low[: end + 1].min() / entry)
  adv = (low[: end + 1].min() / entry - 1) if sign > 0 else (1 - high[: end + 1].max() / entry)
  risk = abs(entry - stop) / entry if stop is not None else None
  ret_after = lambda n_bars: sign * (close[n_bars - 1] / entry - 1) if len(close) >= n_bars else None  # noqa: E731
  return {"outcome": outcome, "exit": float(exit_px), "ret": float(ret), "r": float(ret / risk) if risk else None,
          "mfe": float(fav), "mae": float(adv), "ret_1h": ret_after(H1), "ret_4h": ret_after(H4), "bars": end + 1}


def btcgate_call_random(bars: pd.DataFrame, day: pd.Timestamp, side: str, stop_pct: float | None,
                        target_pct: float | None, horizon: int, n: int = 50, seed: int = 0) -> dict | None:
  """the same side, stop and target distances entered at `n` random bars of the same UTC day: mean return and R"""
  idx = bars.index[(bars["date"].dt.floor("D") == day) & (bars.index + horizon <= bars.index.max() + 1)]
  if not len(idx):
    return None
  rng = np.random.default_rng(seed)
  rets, r_multiples = [], []
  for i in rng.choice(idx, size=min(n, len(idx)), replace=len(idx) < n):
    entry = float(bars.at[i, "open"])
    sign = 1 if side == "long" else -1
    stop = entry * (1 - sign * stop_pct) if stop_pct else None
    target = entry * (1 + sign * target_pct) if target_pct else None
    res = btcgate_call_outcome(bars, int(i), side, entry, stop, target, horizon)
    if res:
      rets.append(res["ret"])
      if res["r"] is not None:
        r_multiples.append(res["r"])
  return {"rand_ret": float(np.mean(rets)) if rets else None, "rand_r": float(np.mean(r_multiples)) if r_multiples else None}


def btcgate_call_price_at(symbol: str, when: pd.Timestamp, get_json, exchange: str = "binance") -> float | None:
  """close of the 1 minute USDT perp candle containing `when` on the bot's exchange (bybit or binance; symbol like
  'HYPEUSDT'), so a late call matches the price on your screen; None if unavailable"""
  start = int(when.floor("1min").timestamp() * 1000)
  try:
    if exchange == "bybit":
      rows = get_json(f"https://api.bybit.com/v5/market/kline?category=linear&symbol={symbol}&interval=1&start={start}&limit=1")
      rows = (rows or {}).get("result", {}).get("list") or []
    else:
      rows = get_json(f"https://fapi.binance.com/fapi/v1/klines?symbol={symbol}&interval=1m&startTime={start}&limit=1")
    return float(rows[0][4]) if rows and int(rows[0][0]) == start else None
  except (TypeError, ValueError, IndexError, AttributeError):
    return None
