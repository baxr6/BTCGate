"""efficacy monitor, scores each component on matured outcomes only (no lookahead)"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

STATUS = ("WORKING", "DECAYING", "DEAD", "REVIVING")


@dataclass
class EfficacyConfig:
  horizon: int = 7  # days until the outcome is known
  move: float = 0.15  # big-move threshold for "lift"
  window: int = 90  # rolling window (days) for the reported metric
  cusum_alarm: float = 8.0  # cusum alarm level, kept high as outcomes overlap
  min_names: int = 10  # coins needed on a day for an IC / hit-rate difference


def btcgate_efficacy_outcomes(panel: pd.DataFrame, cfg: EfficacyConfig | None = None) -> pd.DataFrame:
  """forward return + big move flag per coin per day"""
  cfg = cfg or EfficacyConfig()
  out = []
  for _, coin in panel.sort_values("date").groupby("sym"):
    coin = coin.copy()
    coin["fwd_ret"] = np.log(coin.close.shift(-cfg.horizon) / coin.close)
    future_high = coin.high[::-1].rolling(cfg.horizon, min_periods=cfg.horizon).max()[::-1].shift(-1)
    future_low = coin.low[::-1].rolling(cfg.horizon, min_periods=cfg.horizon).min()[::-1].shift(-1)
    big = (future_high >= coin.close * (1 + cfg.move)) | (future_low <= coin.close * (1 - cfg.move))
    coin["big_move"] = big.astype(float).where(future_high.notna())
    out.append(coin)
  return pd.concat(out)


def btcgate_daily_metric(
  panel: pd.DataFrame, col: str, kind: str, sign: float = 1.0, level: float = 2, cfg: EfficacyConfig | None = None
) -> pd.Series:
  """one number per day, lift or signed rank ic, indexed by signal date"""
  cfg = cfg or EfficacyConfig()
  by_day = {}
  for day, coins in panel.groupby("date"):
    if kind == "lift":
      coins = coins.dropna(subset=[col, "big_move"])
      flagged = coins[coins[col] >= level]
      if len(coins) >= cfg.min_names and len(flagged) >= 3:
        by_day[day] = flagged.big_move.mean() - coins.big_move.mean()
    else:
      coins = coins.dropna(subset=[col, "fwd_ret"])
      if len(coins) >= cfg.min_names:
        by_day[day] = sign * coins[col].rank().corr(coins.fwd_ret.rank())
  return pd.Series(by_day).sort_index()


def btcgate_efficacy_status(
  metric: pd.Series, ref: tuple[str, str], cfg: EfficacyConfig | None = None, start: str | None = None
) -> pd.DataFrame:
  """rolling metric, cusum and status per day, everything lagged by horizon"""
  cfg = cfg or EfficacyConfig()
  matured = metric.shift(cfg.horizon, freq="D").dropna()  # re-index to the day the outcome is known
  tz = matured.index.tz
  base = matured[(matured.index >= pd.Timestamp(ref[0], tz=tz)) & (matured.index <= pd.Timestamp(ref[1], tz=tz))]
  ref_mean, ref_std = base.mean(), base.std(ddof=1)
  delta = max(ref_mean / ref_std, 1e-9) if ref_std > 0 else 1e-9
  slack = delta / 2.0
  zscores = (matured - ref_mean) / ref_std if ref_std > 0 else matured * 0.0
  rolling = matured.rolling(cfg.window, min_periods=cfg.window // 2).mean()
  monitor_start = pd.Timestamp(start, tz=tz) if start else pd.Timestamp(ref[1], tz=tz) + pd.Timedelta(days=1)
  cusum_down = cusum_up = 0.0
  state = "WORKING"
  rows = []
  for day, z_day in zscores.items():
    if day < monitor_start:  # reference / pre-monitoring: no accumulation
      rows.append((day, matured[day], rolling.get(day, np.nan), 0.0, 0.0, "WORKING"))
      continue
    cusum_down = max(0.0, cusum_down - z_day - slack)  # evidence the mean fell from ref_mean towards 0
    if state in ("DEAD", "REVIVING"):  # evidence it rose back above 0
      cusum_up = max(0.0, cusum_up + (z_day + delta) - slack)
    else:
      cusum_up = 0.0
    rolling_now = rolling.get(day, np.nan)
    has_rolling = rolling_now == rolling_now  # not nan
    if state in ("WORKING", "REVIVING") and cusum_down > cfg.cusum_alarm:
      state = "DECAYING"
    if state == "DECAYING" and has_rolling and rolling_now <= 0:
      state = "DEAD"
      cusum_up = 0.0
    if state == "DECAYING" and cusum_down == 0.0:
      state = "WORKING"
    if state == "DEAD" and cusum_up > cfg.cusum_alarm:
      state = "REVIVING"
      cusum_down = 0.0
    if state == "REVIVING" and has_rolling and rolling_now >= ref_mean / 2:
      state = "WORKING"
    rows.append((day, matured[day], rolling_now, cusum_down, cusum_up, state))
  out = pd.DataFrame(rows, columns=["date", "metric", "rolling", "cusum_down", "cusum_up", "status"]).set_index("date")
  out.attrs.update({"mu0": ref_mean, "sd": ref_std})
  return out


def btcgate_efficacy_transitions(status_table: pd.DataFrame) -> pd.DataFrame:
  """only the days a component changed status"""
  status = status_table.status
  cols = [col for col in ("status", "rolling", "t", "cusum_down", "cusum_up") if col in status_table.columns]
  return status_table[status != status.shift(1)][cols]


def btcgate_efficacy_status_v2(
  metric: pd.Series,
  ref: tuple[str, str],
  cfg: EfficacyConfig | None = None,
  start: str | None = None,
  weeks: int = 26,
  dwell: int = 8,
  t_work: float = 2.0,
  t_leave: float = 1.0,
  t_revive: float = 1.5,
) -> pd.DataFrame:
  """weekly status for weak signals, t-stat with hysteresis and min dwell"""
  cfg = cfg or EfficacyConfig()
  matured = metric.shift(cfg.horizon, freq="D").dropna()
  weekly = matured.resample("W").mean().dropna()  # one number per week (7-day outcomes -> ~independent)
  tz = weekly.index.tz
  base = weekly[(weekly.index >= pd.Timestamp(ref[0], tz=tz)) & (weekly.index <= pd.Timestamp(ref[1], tz=tz))]
  ref_mean = base.mean()
  monitor_start = pd.Timestamp(start, tz=tz) if start else pd.Timestamp(ref[1], tz=tz)
  rolling_mean = weekly.rolling(weeks, min_periods=weeks // 2).mean()
  rolling_std = weekly.rolling(weeks, min_periods=weeks // 2).std(ddof=1)
  n_weeks = weekly.rolling(weeks, min_periods=weeks // 2).count()
  t_stat = rolling_mean / (rolling_std / np.sqrt(n_weeks))
  state, weeks_in_state, rows = "WORKING", 0, []
  for week in weekly.index:
    if week <= monitor_start:
      rows.append((week, weekly[week], rolling_mean[week], t_stat[week], "WORKING"))
      continue
    weeks_in_state += 1
    mean_now, t_now = rolling_mean[week], t_stat[week]
    if state == "WORKING":
      target = "DEAD" if mean_now <= 0 else ("DECAYING" if t_now < t_leave else "WORKING")
    elif state == "DECAYING":
      target = "DEAD" if mean_now <= 0 else ("WORKING" if t_now >= t_work and mean_now >= ref_mean / 2 else "DECAYING")
    elif state == "DEAD":
      target = "REVIVING" if t_now >= t_revive else "DEAD"
    else:  # REVIVING
      target = "DEAD" if mean_now <= 0 else ("WORKING" if t_now >= t_work and mean_now >= ref_mean / 2 else "REVIVING")
    if target != state and weeks_in_state >= dwell:
      state, weeks_in_state = target, 0
    rows.append((week, weekly[week], mean_now, t_now, state))
  out = pd.DataFrame(rows, columns=["date", "metric", "rolling", "t", "status"]).set_index("date")
  out.attrs.update({"mu0": ref_mean, "sd": base.std(ddof=1)})
  return out
