"""validation, causality / warm-up / separation vs random labels / lag / gate backtest"""

from __future__ import annotations

from typing import Callable, Iterable

import numpy as np
import pandas as pd

WARMUP = -9

DEFAULT_ERAS = {
  "2017_bubble_crash": ("2017-01-01", "2018-12-31"),
  "2019_rebound": ("2019-01-01", "2019-12-31"),
  "2020_21_bull": ("2020-01-01", "2021-12-31"),
  "2022_bear": ("2022-01-01", "2022-12-31"),
  "2023_24_etf": ("2023-01-01", "2024-12-31"),
  "2025_26": ("2025-01-01", "2026-12-31"),
}


# causality / warm-up
def btcgate_check_causality(
  fn: Callable[[pd.DataFrame], pd.DataFrame],
  df: pd.DataFrame,
  columns: Iterable[str],
  n_points: int = 25,
  min_rows: int = 300,
  atol: float = 1e-9,
  seed: int = 0,
) -> pd.DataFrame:
  """recompute on df[:t+1] and compare row t, any mismatch = lookahead"""
  full = fn(df)
  rng = np.random.default_rng(seed)
  n_checks = min(n_points, len(df) - min_rows - 1)
  cut_rows = np.sort(rng.choice(np.arange(min_rows, len(df) - 1), size=n_checks, replace=False))
  rows = []
  for cut in cut_rows:
    truncated = fn(df.iloc[: cut + 1])
    for col in columns:
      full_value, cut_value = full[col].iloc[cut], truncated[col].iloc[-1]
      both_nan = pd.isna(full_value) and pd.isna(cut_value)
      both_set = not pd.isna(full_value) and not pd.isna(cut_value)
      ok = both_nan or (both_set and abs(float(full_value) - float(cut_value)) <= atol)
      rows.append({"t": int(cut), "column": col, "full": full_value, "truncated": cut_value, "ok": bool(ok)})
  return pd.DataFrame(rows)


def btcgate_check_warmup(
  fn: Callable[[pd.DataFrame], pd.DataFrame],
  df: pd.DataFrame,
  columns: Iterable[str],
  histories: Iterable[int] = (800, 1200, 2000),
  n_points: int = 40,
  seed: int = 1,
) -> pd.DataFrame:
  """last N candles vs full history at random points, like recursive-analysis"""
  rng = np.random.default_rng(seed)
  longest = max(histories)
  check_rows = np.sort(rng.choice(np.arange(longest, len(df)), size=min(n_points, len(df) - longest), replace=False))
  records = []
  for row in check_rows:
    full_last = fn(df.iloc[: row + 1]).iloc[-1]
    for history in histories:
      short_last = fn(df.iloc[row + 1 - history : row + 1]).iloc[-1]
      for col in columns:
        full_value, short_value = full_last[col], short_last[col]
        if pd.isna(full_value) or pd.isna(short_value):
          diff = np.nan if (pd.isna(full_value) and pd.isna(short_value)) else np.inf
        else:
          diff = abs(float(full_value) - float(short_value))
        records.append({"t": int(row), "history": history, "column": col, "abs_diff": diff})
  return (
    pd.DataFrame(records)
    .groupby(["column", "history"])
    .agg(max_abs_diff=("abs_diff", "max"), mismatch_rate=("abs_diff", lambda diffs: float((diffs > 1e-9).mean())))
  )


# forward statistics
def btcgate_forward_frame(close: pd.Series, horizons=(1, 3, 7, 30), adverse=-0.05) -> pd.DataFrame:
  """forward returns, realised vol and worst excursion per horizon"""
  log_close = np.log(close.astype(float))
  returns = log_close.diff()
  out = {}
  for horizon in horizons:
    out[f"fret_{horizon}"] = log_close.shift(-horizon) - log_close
    if horizon > 1:
      out[f"fvol_{horizon}"] = returns[::-1].rolling(horizon, min_periods=horizon).std()[::-1].shift(-1)
    else:
      out[f"fvol_{horizon}"] = returns.shift(-1).abs()
    future_low = close[::-1].rolling(horizon, min_periods=horizon).min()[::-1].shift(-1)
    out[f"fworst_{horizon}"] = future_low / close - 1.0
    out[f"fadverse_{horizon}"] = (
      (out[f"fworst_{horizon}"] < adverse).astype(float).where(out[f"fworst_{horizon}"].notna())
    )
  return pd.DataFrame(out, index=close.index)


def btcgate_forward_stats(labels: pd.Series, forward: pd.DataFrame) -> pd.DataFrame:
  """count / mean / median of forward columns per state"""
  warm = labels != WARMUP
  stats = forward[warm].groupby(labels[warm]).agg(["mean", "median"])
  stats.columns = [f"{col}_{stat}" for col, stat in stats.columns]
  stats.insert(0, "share", labels[warm].value_counts(normalize=True).sort_index())
  stats.insert(0, "n", labels[warm].value_counts().sort_index())
  return stats


def btcgate_runs(labels: pd.Series) -> pd.DataFrame:
  """one row per run of the same state"""
  values = labels.to_numpy()
  if len(values) == 0:
    return pd.DataFrame(columns=["state", "start", "length"])
  change = np.flatnonzero(np.r_[True, values[1:] != values[:-1]])
  lengths = np.diff(np.r_[change, len(values)])
  return pd.DataFrame({"state": values[change], "start": change, "length": lengths})


def btcgate_shuffle_runs(labels: pd.Series, rng: np.random.Generator) -> pd.Series:
  """random labels with the same run lengths"""
  runs = btcgate_runs(labels)
  order = rng.permutation(len(runs))
  states = np.repeat(runs["state"].to_numpy()[order], runs["length"].to_numpy()[order])
  return pd.Series(states, index=labels.index)


def btcgate_separation_stat(labels: pd.Series, target: pd.Series, hi_state, lo_state) -> float:
  usable = (labels != WARMUP) & target.notna()
  hi_mean = target[usable & (labels == hi_state)].mean()
  lo_mean = target[usable & (labels == lo_state)].mean()
  return float(hi_mean - lo_mean)


def btcgate_separation_test(
  labels: pd.Series, target: pd.Series, hi_state, lo_state, n_sims: int = 500, seed: int = 0
) -> dict:
  """state spread vs random labels, one sided p"""
  rng = np.random.default_rng(seed)
  observed = btcgate_separation_stat(labels, target, hi_state, lo_state)
  valid = labels != WARMUP
  core = labels[valid]
  sims = np.empty(n_sims)
  for i in range(n_sims):
    fake = labels.copy()
    fake[valid] = btcgate_shuffle_runs(core, rng).to_numpy()
    sims[i] = btcgate_separation_stat(fake, target, hi_state, lo_state)
  sims = sims[~np.isnan(sims)]
  p_value = float((np.sum(sims >= observed) + 1) / (len(sims) + 1)) if len(sims) else np.nan
  return {
    "observed": observed,
    "random_mean": float(np.mean(sims)) if len(sims) else np.nan,
    "random_p95": float(np.quantile(sims, 0.95)) if len(sims) else np.nan,
    "p_value": p_value,
  }


def btcgate_persistence(labels: pd.Series, lags=(1, 3, 7)) -> pd.DataFrame:
  """chance the state is the same k bars later"""
  warm = labels != WARMUP
  rows = {}
  for lag in lags:
    later = labels.shift(-lag)
    same = (labels == later) & warm & (later != WARMUP)
    valid = warm & later.notna() & (later != WARMUP)
    rows[f"p_same_{lag}"] = same[valid].groupby(labels[valid]).mean()
  return pd.DataFrame(rows)


# flips, durations, lag
def btcgate_flip_stats(labels: pd.Series, bars_per_year: float) -> dict:
  warm_labels = labels[labels != WARMUP]
  if warm_labels.empty:
    return {}
  runs = btcgate_runs(warm_labels)
  flips = max(len(runs) - 1, 0)
  years = len(warm_labels) / bars_per_year
  run_length = runs["length"]
  return {
    "flips_per_year": flips / years if years > 0 else np.nan,
    "median_run": float(run_length.median()),
    "p10_run": float(run_length.quantile(0.1)),
    "p90_run": float(run_length.quantile(0.9)),
    "share_runs_le_5": float((run_length <= 5).mean()),
    "years": years,
  }


def btcgate_zigzag_pivots(close: pd.Series, threshold: float = 0.30) -> pd.DataFrame:
  """hindsight peaks / troughs, evaluation only"""
  price = close.to_numpy(float)
  pivots = []
  high_i = low_i = 0
  mode = 0  # 0 undetermined, 1 up-leg, -1 down-leg
  for i in range(1, len(price)):
    if mode == 0:
      if price[i] > price[high_i]:
        high_i = i
      if price[i] < price[low_i]:
        low_i = i
      if price[i] >= price[low_i] * (1 + threshold):
        pivots.append((low_i, -1))
        mode, high_i = 1, i
      elif price[i] <= price[high_i] * (1 - threshold):
        pivots.append((high_i, 1))
        mode, low_i = -1, i
    elif mode == 1:
      if price[i] > price[high_i]:
        high_i = i
      elif price[i] <= price[high_i] * (1 - threshold):
        pivots.append((high_i, 1))
        mode, low_i = -1, i
    else:
      if price[i] < price[low_i]:
        low_i = i
      elif price[i] >= price[low_i] * (1 + threshold):
        pivots.append((low_i, -1))
        mode, high_i = 1, i
  return pd.DataFrame(pivots, columns=["pos", "type"])


def btcgate_turning_point_lag(
  labels: pd.Series, close: pd.Series, threshold: float = 0.30, bear_state=-1, bull_state=1
) -> pd.DataFrame:
  """bars from each pivot to the first label that agrees"""
  pivots = btcgate_zigzag_pivots(close, threshold)
  values = labels.to_numpy()
  out = []
  for pivot_idx, (pos, pivot_type) in enumerate(zip(pivots["pos"], pivots["type"], strict=False)):
    next_pos = pivots["pos"].iloc[pivot_idx + 1] if pivot_idx + 1 < len(pivots) else len(values)
    want = bear_state if pivot_type == 1 else bull_state
    already = bool(values[pos] == want)
    agree = np.flatnonzero(values[pos:next_pos] == want)
    detected = bool(len(agree)) and not already
    out.append(
      {
        "pivot_pos": int(pos),
        "pivot_date": close.index[pos],
        "pivot_type": "peak" if pivot_type == 1 else "trough",
        "already": already,
        "detected": detected,
        "lag_bars": int(agree[0]) if detected else np.nan,
      }
    )
  return pd.DataFrame(out)


def btcgate_lag_summary(lag: pd.DataFrame) -> dict:
  needed = lag[~lag["already"]]
  return {
    "pivots": len(lag),
    "already_positioned": int(lag["already"].sum()),
    "needed_flip": len(needed),
    "detected": int(needed["detected"].sum()),
    "median_lag": float(needed["lag_bars"].median()) if needed["detected"].any() else np.nan,
    "p75_lag": float(needed["lag_bars"].quantile(0.75)) if needed["detected"].any() else np.nan,
  }


# economic value
def btcgate_gate_backtest(
  close: pd.Series,
  labels: pd.Series,
  on_states=(1,),
  cost_bps: float = 10.0,
  bars_per_year: float = 365.0,
  short_states=(),
) -> dict:
  """long / short / flat by label, decided at close t, costs on changes"""
  next_return = np.log(close).diff().shift(-1)
  position = labels.isin(on_states).astype(float) - labels.isin(short_states).astype(float)
  position[labels == WARMUP] = np.nan
  usable = position.notna() & next_return.notna()
  position, next_return = position[usable], next_return[usable]
  turns = position.diff().abs().fillna(0)
  pnl = position * next_return - turns * cost_bps / 1e4
  equity = pnl.cumsum()
  max_dd = (equity - equity.cummax()).min()
  ann_return = pnl.mean() * bars_per_year
  ann_vol = pnl.std() * np.sqrt(bars_per_year)
  return {
    "ann_logret": float(ann_return),
    "sharpe": float(ann_return / ann_vol) if ann_vol > 0 else np.nan,
    "max_dd_log": float(max_dd),
    "exposure": float((position != 0).mean()),
    "turns_per_year": float(turns.sum() / (len(position) / bars_per_year)),
    "p05_bar_pnl": float(pnl.quantile(0.05)),
  }


def btcgate_gate_vs_random(
  close: pd.Series,
  labels: pd.Series,
  on_states=(1,),
  n_sims: int = 300,
  seed: int = 0,
  short_states=(),
  **backtest_kwargs,
) -> dict:
  rng = np.random.default_rng(seed)
  observed = btcgate_gate_backtest(close, labels, on_states, short_states=short_states, **backtest_kwargs)
  valid = labels != WARMUP
  sharpes, drawdowns = [], []
  for _ in range(n_sims):
    fake = labels.copy()
    fake[valid] = btcgate_shuffle_runs(labels[valid], rng).to_numpy()
    result = btcgate_gate_backtest(close, fake, on_states, short_states=short_states, **backtest_kwargs)
    sharpes.append(result["sharpe"])
    drawdowns.append(result["max_dd_log"])
  sharpes, drawdowns = np.array(sharpes), np.array(drawdowns)
  observed["sharpe_pctile_vs_random"] = float((sharpes < observed["sharpe"]).mean())
  observed["maxdd_pctile_vs_random"] = float((drawdowns < observed["max_dd_log"]).mean())  # higher = shallower DD
  return observed


def btcgate_by_era(index: pd.DatetimeIndex, eras: dict = DEFAULT_ERAS) -> pd.Series:
  era = pd.Series("other", index=index)
  for name, (first_day, last_day) in eras.items():
    era[(index >= pd.Timestamp(first_day)) & (index <= pd.Timestamp(last_day))] = name
  return era


# trade labelling
def btcgate_label_trades(
  trades: pd.DataFrame,
  regime: pd.DataFrame,
  label_cols=("btcgate_trend", "btcgate_vol", "btcgate_chop"),
  time_col: str = "open_date",
) -> pd.DataFrame:
  """regime known at entry for each trade (as-of merge on candle close)"""
  trades = trades.copy()
  trades[time_col] = pd.to_datetime(trades[time_col], utc=True)
  states = regime[list(label_cols)].copy()
  states.index = pd.to_datetime(states.index, utc=True)
  states = states.sort_index().reset_index().rename(columns={states.index.name or "index": "_regime_time"})
  return pd.merge_asof(
    trades.sort_values(time_col), states, left_on=time_col, right_on="_regime_time", direction="backward"
  )


def btcgate_trade_stats_by_state(
  labelled: pd.DataFrame, state_col: str, profit_col: str = "profit_ratio"
) -> pd.DataFrame:
  profit = labelled.groupby(state_col)[profit_col]
  return pd.DataFrame(
    {
      "trades": profit.size(),
      "mean": profit.mean(),
      "median": profit.median(),
      "win_rate": profit.apply(lambda profits: (profits > 0).mean()),
      "profit_factor": profit.apply(
        lambda profits: profits[profits > 0].sum() / -profits[profits < 0].sum() if (profits < 0).any() else np.inf
      ),
    }
  )
