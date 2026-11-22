"""flow axis (experimental), liqs / crowd / taker scores + loaders, weak in 2025-26"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd


@dataclass
class FlowConfig:
  min_days: int = 60
  liq_len: int = 30  # liquidation spike baseline (bars)
  crowd_len: int = 60  # crowd long/short ratio baseline (bars)
  taker_len: int = 30  # taker-buy share baseline (bars)

  def to_dict(self) -> dict:
    return asdict(self)


def btcgate_z(series: pd.Series, window: int, min_periods: int) -> pd.Series:
  """z vs the previous `window` rows, the current row left out"""
  rolling = series.rolling(window, min_periods=min_periods)
  return (series - rolling.mean().shift(1)) / rolling.std().shift(1)


def btcgate_compute_flow(df: pd.DataFrame, cfg: FlowConfig | None = None, prefix: str = "btcgate_") -> pd.DataFrame:
  """flow scores from whatever input columns exist, row t uses rows <= t"""
  cfg = cfg or FlowConfig()
  out = df.copy()
  early = np.arange(len(out)) < cfg.min_days
  nan = pd.Series(np.nan, index=out.index)
  if {"liq_long", "liq_short"} <= set(out.columns):
    liq_long = out["liq_long"].astype(float).fillna(0.0)
    liq_short = out["liq_short"].astype(float).fillna(0.0)
    min_rows = min(cfg.min_days, cfg.liq_len)
    out[prefix + "liq_long_z"] = btcgate_z(np.log1p(liq_long), cfg.liq_len, min_rows)
    out[prefix + "liq_short_z"] = btcgate_z(np.log1p(liq_short), cfg.liq_len, min_rows)
    liq_total = liq_long + liq_short
    out[prefix + "liq_imb"] = ((liq_short - liq_long) / liq_total).where(liq_total > 0)
  else:
    for col in ("liq_long_z", "liq_short_z", "liq_imb"):
      out[prefix + col] = nan
  out[prefix + "crowd_z"] = (
    btcgate_z(out["gls"].astype(float), cfg.crowd_len, min(cfg.min_days, cfg.crowd_len))
    if "gls" in out.columns
    else nan
  )
  if "taker_share" in out.columns or {"taker_buy_volume", "volume"} <= set(out.columns):
    share = (
      out["taker_share"].astype(float)
      if "taker_share" in out.columns
      else out["taker_buy_volume"].astype(float) / out["volume"].astype(float).replace(0, np.nan)
    )
    out[prefix + "taker_z"] = btcgate_z(share, cfg.taker_len, min(cfg.min_days, cfg.taker_len))
  else:
    out[prefix + "taker_z"] = nan
  for col in ("liq_long_z", "liq_short_z", "liq_imb", "crowd_z", "taker_z"):
    out.loc[early, prefix + col] = np.nan
  return out


# loaders
def btcgate_load_vision_daily(
  base: str, root: str = "/freqtrade/user_data/data/binance/vision"
) -> pd.DataFrame | None:
  """daily frame from data.vision klines + metrics, index = daily open"""
  klines_file, metrics_file = f"{root}/klines_1d/{base}.feather", f"{root}/metrics_1h/{base}.feather"
  if not os.path.exists(klines_file):
    return None
  cols = ["open", "high", "low", "close", "volume", "taker_buy_volume"]
  daily = pd.read_feather(klines_file).set_index("date")[cols].astype(float)
  if os.path.exists(metrics_file):
    metrics = pd.read_feather(metrics_file).set_index("date")
    agg = metrics.resample("1D").agg(
      {
        "sum_open_interest_value": "last",
        "count_long_short_ratio": "last",
        "sum_toptrader_long_short_ratio": "last",
        "sum_taker_long_short_vol_ratio": "mean",
      }
    )
    agg.columns = ["oi_value", "gls", "tls", "taker_ls"]
    daily = daily.join(agg, how="left")
  return daily


COINALYZE_API = "https://api.coinalyze.net/v1"
COINALYZE_FEEDS = ("liquidations", "taker", "crowd", "oi")
# coinalyze bills per symbol (40/min), so fewer venues = faster
COINALYZE_DEFAULT_EXCHANGES = frozenset({"Binance", "Bybit", "OKX", "Bitget", "Hyperliquid"})
COINALYZE_V22_EXCHANGES = frozenset(
  {
    "Binance",
    "Bybit",
    "OKX",
    "Bitget",
    "Gate.io",
    "Huobi",
    "HTX",
    "Deribit",
    "BitMEX",
    "Kraken",
    "Hyperliquid",
    "Coinbase",
  }
)  # the set the liquidation research used


def btcgate_coinalyze_get(path: str, key: str):
  """get a coinalyze endpoint, handles 429 retry-after and retries"""
  for _ in range(12):
    try:
      request = urllib.request.Request(COINALYZE_API + path, headers={"api-key": key})
      with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())
    except urllib.error.HTTPError as e:
      if e.code == 429:
        time.sleep(float(e.headers.get("Retry-After", "10")) + 1)
        continue
      raise
    except Exception:  # noqa: BLE001
      time.sleep(3)
  return []


def btcgate_fetch_coinalyze(
  bases,
  key: str | None = None,
  feeds=COINALYZE_FEEDS,
  exchanges=COINALYZE_DEFAULT_EXCHANGES,
  since: int = 1577836800,
  quotes=("USDT", "USDC"),
  calls_per_min: float = 38.0,
  pause: float | None = None,
) -> dict:
  """daily cross exchange flow per coin from coinalyze, summed over usdt/usd/usdc perps"""
  key = key or os.environ.get("COINALYZE_API_KEY")
  if not key:
    raise RuntimeError("Coinalyze key missing: pass key= or set COINALYZE_API_KEY")
  exchange_names = {exchange["code"]: exchange["name"] for exchange in btcgate_coinalyze_get("/exchanges", key)}
  want = set(bases)
  markets = [
    market
    for market in btcgate_coinalyze_get("/future-markets", key)
    if market.get("is_perpetual")
    and market["quote_asset"] in quotes
    and market["base_asset"] in want
    and exchange_names.get(market["exchange"], "") != "Polymarket"
    and (exchanges is None or exchange_names.get(market["exchange"], "") in exchanges)
  ]
  now, parts = int(time.time()), {}

  def fetch(batch_markets, endpoint, extra, parse):
    for i in range(0, len(batch_markets), 20):
      coin_of = {market["symbol"]: market["base_asset"] for market in batch_markets[i : i + 20]}
      response = btcgate_coinalyze_get(
        f"/{endpoint}?symbols={','.join(coin_of)}&interval=daily&from={since}&to={now}{extra}", key
      )
      for item in response or []:
        coin = coin_of.get(item.get("symbol"))
        if coin and item.get("history"):
          history = pd.DataFrame(item["history"])
          history["date"] = pd.to_datetime(history["t"], unit="s", utc=True)
          parts.setdefault(coin, []).append(parse(history.set_index("date")))
      time.sleep(max(pause or 0.0, len(coin_of) * 60.0 / calls_per_min))  # symbols are the billing unit

  if "liquidations" in feeds:
    fetch(
      markets,
      "liquidation-history",
      "&convert_to_usd=true",
      lambda frame: frame[["l", "s"]].rename(columns={"l": "liq_long", "s": "liq_short"}),
    )
  if "taker" in feeds:
    fetch(
      [
        market
        for market in markets
        if market.get("has_buy_sell_data") and market.get("oi_lq_vol_denominated_in") == "BASE_ASSET"
      ],
      "ohlcv-history",
      "",
      lambda frame: frame[["bv", "v"]].rename(columns={"bv": "cz_buy", "v": "cz_vol"}),
    )
  if "crowd" in feeds:
    fetch(
      [market for market in markets if market.get("has_long_short_ratio_data")],
      "long-short-ratio-history",
      "",
      lambda frame: pd.DataFrame({"cz_long": frame["l"], "cz_ls_n": 1.0}),
    )
  if "oi" in feeds:
    fetch(
      markets,
      "open-interest-history",
      "&convert_to_usd=true",
      lambda frame: frame[["c"]].rename(columns={"c": "oi_value"}),
    )

  out = {}
  for coin, frames in parts.items():
    daily = pd.concat(frames).groupby(level=0).sum(min_count=1)
    if {"cz_buy", "cz_vol"} <= set(daily.columns):
      daily["taker_share"] = daily["cz_buy"] / daily["cz_vol"].replace(0, np.nan)
    if {"cz_long", "cz_ls_n"} <= set(daily.columns):
      long_pct = daily["cz_long"] / daily["cz_ls_n"]
      daily["gls"] = long_pct / (100.0 - long_pct).replace(0, np.nan)
    temp_cols = ("cz_buy", "cz_vol", "cz_long", "cz_ls_n")
    out[coin] = daily.drop(columns=[column for column in temp_cols if column in daily.columns])
  return out


def btcgate_fetch_coinalyze_liquidations(
  bases, key: str | None = None, exchanges=COINALYZE_V22_EXCHANGES, since: int = 1577836800, pause: float | None = None
) -> dict:
  """daily liqs per coin on the old 12 venue set"""
  return btcgate_fetch_coinalyze(
    bases,
    key=key,
    feeds=("liquidations",),
    exchanges=exchanges,
    since=since,
    quotes=("USDT", "USD", "USDC"),
    pause=pause,
  )
