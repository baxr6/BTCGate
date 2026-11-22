"""fast turbulence: last-15m volume vs 25 days of 15m candles, flags a big move hours before the 24h layer"""

import numpy as np
import pandas as pd


def btcgate_fast_volume(
  candles_5m: pd.DataFrame,
  candles_15m: pd.DataFrame,
  z_high: float = 3.0,
  days: int = 25,
  prefix: str = "btcgate_f_",
) -> pd.DataFrame:
  """z of the sliding 3 x 5m volume sum vs the previous `days` of closed 15m candles.
  freqtrade candles (date = candle open). The baseline comes from the 15m candles (a 15m candle's volume is the sum of
  its three 5m candles), so live needs 25 days of 15m, not of 5m. 25 days (tested: 30) fits binance's startup limit,
  92-96 % the same flags as 30 days. Baseline of 15m candle D is usable from the 5m candle closing with it (D + 10m),
  and it leaves out D itself, same as the tested version."""
  window = days * 96
  log_volume_15m = np.log(candles_15m["volume"].astype(float).replace(0, np.nan))
  baseline = candles_15m[["date"]].copy()
  baseline["mean"] = log_volume_15m.rolling(window, min_periods=int(window * 0.7)).mean().shift(1).to_numpy()
  baseline["std"] = log_volume_15m.rolling(window, min_periods=int(window * 0.7)).std().shift(1).to_numpy()
  baseline["date"] = (baseline["date"] + pd.Timedelta(minutes=10)).astype(candles_5m["date"].dtype)
  current = candles_5m[["date", "volume"]].copy()
  current["log_volume"] = np.log(current["volume"].astype(float).rolling(3, min_periods=3).sum().replace(0, np.nan))
  merged = pd.merge_asof(current.sort_values("date"), baseline.sort_values("date"), on="date", direction="backward")
  volume_z = ((merged["log_volume"] - merged["mean"]) / merged["std"]).to_numpy()
  return pd.DataFrame(
    {prefix + "vol_z": volume_z, prefix + "vol": (volume_z >= z_high).astype("int8")}, index=candles_5m.sort_values("date").index
  )


def btcgate_fast_oi(
  candles_5m: pd.DataFrame,
  oi: pd.DataFrame,
  z_high: float = 3.0,
  days: int = 30,
  prefix: str = "btcgate_f_",
) -> pd.DataFrame:
  """z of the last hour's open interest change vs the previous `days` of hourly changes, on every 5m candle.
  oi: date (snapshot time, as the exchange api stamps it), open_interest. Each candle uses the latest snapshot at or
  before its open (a 5 minute margin for late api data). z is signed: + = leverage building, - = leverage flushing.
  The flag is the build-up only (validated); the signed z is kept so a direction rule can use both sides later."""
  snaps = oi.set_index("date")["open_interest"].astype(float)
  snaps = snaps[snaps.index == snaps.index.floor("5min")]
  snaps = snaps[~snaps.index.duplicated(keep="last")].sort_index()
  log_oi = np.log(snaps.replace(0, np.nan))
  hour_ago = log_oi.reindex(log_oi.index - pd.Timedelta(hours=1)).to_numpy()
  change = pd.Series(log_oi.to_numpy() - hour_ago, index=log_oi.index)  # 1h change at every snapshot
  on_hour = change[change.index == change.index.floor("1h")]
  on_hour = (
    on_hour.reindex(pd.date_range(on_hour.index.min(), on_hour.index.max(), freq="1h")) if len(on_hour) else on_hour
  )
  window = days * 24
  mean = on_hour.rolling(window, min_periods=int(window * 0.7)).mean().shift(1)
  std = on_hour.rolling(window, min_periods=int(window * 0.7)).std().shift(1)
  hour = change.index.floor("1h")
  change_z = (change - mean.reindex(hour).to_numpy()) / std.reindex(hour).to_numpy()
  snap_z = pd.DataFrame({"date": change_z.index.astype(candles_5m["date"].dtype), "z": change_z.to_numpy()})
  merged = pd.merge_asof(
    candles_5m[["date"]].sort_values("date"), snap_z, on="date", direction="backward", tolerance=pd.Timedelta("10min")
  )
  z_out = merged["z"].to_numpy()
  return pd.DataFrame(
    {prefix + "oi_z": z_out, prefix + "oi": (z_out >= z_high).astype("int8")},
    index=candles_5m.sort_values("date").index,
  )


def btcgate_fast_dir(
  candles_5m: pd.DataFrame,
  vol_flag: pd.Series,
  coin_1h: pd.DataFrame,
  btc_1h: pd.DataFrame,
  prefix: str = "btcgate_f_",
  crypto: bool = True,
) -> pd.DataFrame:
  """direction lean on a fast volume switch-on, +1 up / -1 down / 0 none, and which rule fired.
  catchup (+1): switch-on (first in 24h) while BTC is above its 50 day mean, the coin sits in the top 44 % of its
  30 day range and has lagged BTC over 30 days (rotation into a laggard, so BTC itself never gets a call). Confirmed 2021-26 binance + bybit prices,
  ~56-60 % right vs ~50 % without a spike. catchup_base (experimental): the same call when the coin also had a switch-on
  at the bottom of its 30 day range (pos30 < 0.05) in the previous 7 days, ~71 % right on 72 calls 2024-26 vs ~58 %.
  Catchup is a crypto rotation rule: stock, etf, commodity and fx perps (crypto=False) never get it.
  There is no down rule yet, -1 is kept for one.
  warn / warn_why = absorb (experimental warning, not a direction): first switch-on while BTC is below its 50 day mean,
  price did not rise over the spike's 15 minutes (<= +0.5 %) and the coin sits in the bottom 18 % of its 30 day range.
  A -10 % move before +10 % is more likely (53.8 / 49.5 / 66.1 % vs 47.9 / 45.8 / 41.9 % without a spike, 2021-23 /
  2024-25 / 2026), but it often bounces within 3 days, so use it to protect longs, not to call a trend.
  Slow context comes from closed 1h candles (the monitor loads 8.5 days of 5m), the spike from the 5m candle."""
  hourly = coin_1h.set_index("date").sort_index()
  btc = btc_1h.set_index("date").sort_index()
  btc_up = (btc["close"] > btc["close"].rolling(1200, min_periods=720).mean()).astype(float)
  high30 = hourly["high"].rolling(720, min_periods=720).max()
  low30 = hourly["low"].rolling(720, min_periods=720).min()
  coin_30d = np.log(hourly["close"]) - np.log(hourly["close"].shift(720))
  btc_30d = (np.log(btc["close"]) - np.log(btc["close"].shift(720))).reindex(hourly.index)
  ctx = pd.DataFrame(
    {
      "date": hourly.index + pd.Timedelta(minutes=55),  # a 1h candle is usable from the 5m candle closing with it
      "btc_up": btc_up.reindex(hourly.index).to_numpy(),
      "high30": high30.to_numpy(),
      "low30": low30.to_numpy(),
      "rel30": (coin_30d - btc_30d).to_numpy(),
    }
  )
  ctx["date"] = ctx["date"].astype(candles_5m["date"].dtype)
  frame = candles_5m[["date", "close"]].assign(flag=np.asarray(vol_flag, dtype=float)).sort_values("date")
  frame = pd.merge_asof(frame, ctx.sort_values("date"), on="date", direction="backward")
  switch = (frame["flag"] == 1) & (frame["flag"].shift(1) == 0)
  recent = switch.astype(int).shift(1).rolling(288, min_periods=1).max() == 1  # an earlier switch-on in 24 h
  first = switch & ~recent
  pos30 = (frame["close"] - frame["low30"]) / (frame["high30"] - frame["low30"])
  catchup = first & (frame["btc_up"] == 1) & (pos30 >= 0.56) & (frame["rel30"] < 0)  # BTC itself is never behind BTC
  catchup &= crypto
  base = switch & (pos30 < 0.05)  # a spike at the 30 day low
  based = base.astype(int).shift(1).rolling(2016, min_periods=1).max() == 1  # one in the previous 7 days
  direction = np.where(catchup, 1, 0).astype("int8")
  why = np.where(catchup & based, "catchup_base", np.where(catchup, "catchup", ""))
  r15 = np.log(frame["close"]) - np.log(frame["close"].shift(3))  # price move over the 15m spike window
  absorb = first & (frame["btc_up"] == 0) & (r15 <= 0.005) & (pos30 < 0.18)
  return pd.DataFrame(
    {
      prefix + "dir": direction,
      prefix + "dir_why": why,
      prefix + "warn": absorb.to_numpy().astype("int8"),
      prefix + "warn_why": np.where(absorb, "absorb", ""),
    },
    index=candles_5m.sort_values("date").index,
  )


def btcgate_oi_change(candles_5m: pd.DataFrame, oi: pd.DataFrame, days: int = 30, prefix: str = "btcgate_") -> pd.DataFrame:
  """5 minute open interest change as a percentile of the previous `days` of 5 minute changes (cut-offs refreshed once a
  UTC day, causal). oi_pct: 0 = the biggest flush, 1 = the biggest build-up; oi_ext = 2 x |oi_pct - 0.5|, both tails.
  Each candle uses the latest snapshot at or before its open, like btcgate_fast_oi. Information, not direction: both
  tails come before more volatility (big 4 h moves ~1.2-1.4x as likely at the 1 % tails, lab a2_rare)."""
  snaps = oi.set_index("date")["open_interest"].astype(float)
  snaps = snaps[snaps.index == snaps.index.floor("5min")]
  snaps = snaps[~snaps.index.duplicated(keep="last")].sort_index()
  log_oi = np.log(snaps.replace(0, np.nan))
  change = pd.Series(log_oi.to_numpy() - log_oi.reindex(log_oi.index - pd.Timedelta(minutes=5)).to_numpy(), index=log_oi.index)
  change = change.replace([np.inf, -np.inf], np.nan)
  grid = np.linspace(0.005, 0.995, 199)
  day = change.index.floor("D")
  vals, pct = change.to_numpy(), np.full(len(change), np.nan)
  for today in day.unique():
    past_start, past_end = np.searchsorted(day, today - pd.Timedelta(days=days)), np.searchsorted(day, today)
    past = vals[past_start:past_end]
    past = past[np.isfinite(past)]
    if len(past) < days * 288 * 0.7:
      continue
    cuts = np.quantile(past, grid)
    today_start, today_end = past_end, np.searchsorted(day, today, side="right")
    pct[today_start:today_end] = np.where(np.isfinite(vals[today_start:today_end]), np.interp(vals[today_start:today_end], cuts, grid), np.nan)
  snap = pd.DataFrame({"date": change.index.astype(candles_5m["date"].dtype), "pct": pct})
  merged = pd.merge_asof(
    candles_5m[["date"]].sort_values("date"), snap, on="date", direction="backward", tolerance=pd.Timedelta("10min")
  )
  merged_pct = merged["pct"].to_numpy()
  return pd.DataFrame({prefix + "oi_pct": merged_pct, prefix + "oi_ext": 2 * np.abs(merged_pct - 0.5)}, index=candles_5m.sort_values("date").index)
