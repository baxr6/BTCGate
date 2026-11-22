"""big-move probability: chance of a 4 h move >= 3x the coin's usual 4 h move, from recent volatility plus fast volume, DVOL
and the US-open hour. A risk number for sizing, not a direction. Weights fitted on major15 2021-23 and frozen; checked on
major15 2024-26 and 15 unseen alts (lab orderflow/risk_live.py): ROC-AUC 0.716 / 0.704 vs 0.705 / 0.695
for volatility alone, Diebold-Mariano t 8.6 / 10.6."""

from __future__ import annotations

import numpy as np
import pandas as pd

# intercept, log vol 1h ratio, log vol 24h ratio, fast volume z (clipped -3..10), dvol 6h change, us_open
RISK_WEIGHTS = (-2.6949, 0.1636, 1.2658, 0.2406, 2.5231, 0.2379)  # lab orderflow/rl_weights.csv, fit 01/10/2026


def btcgate_risk_features(candles_15m: pd.DataFrame, days: int = 30) -> pd.DataFrame:
  """per closed 15m candle: realized vol of the last 1 h (4 bars) and 24 h (96 bars) over the coin's median |15m return| of
  the previous `days` (refreshed daily, causal), as logs"""
  candles = candles_15m.sort_values("date")
  abs_returns = np.log(candles["close"].astype(float)).diff().abs()
  day = candles["date"].dt.floor("D")
  med = abs_returns.groupby(day).median()
  base = med.rolling(days, min_periods=int(days * 0.7)).median().shift(1)  # median of daily medians, previous days only
  scale = day.map(base).to_numpy()
  floor = 0.05  # a dead hour (no move at all) would be log(0); 5 % of the usual move is the floor
  return pd.DataFrame({"date": candles["date"].to_numpy(),
                       "v1h": np.log(np.maximum(abs_returns.rolling(4).mean().to_numpy() / scale, floor)),
                       "v24h": np.log(np.maximum(abs_returns.rolling(96).mean().to_numpy() / scale, floor))})


def btcgate_risk_prob(features: pd.DataFrame, fast_vol_z, dvol_6h, us_open, prefix: str = "btcgate_") -> pd.DataFrame:
  """probability of a big 4 h move (base rate ~11 %); NaN while any input is missing"""
  inputs = np.column_stack([np.ones(len(features)), features["v1h"], features["v24h"],
                       np.clip(np.asarray(fast_vol_z, float), -3, 10), np.asarray(dvol_6h, float), np.asarray(us_open, float)])
  return pd.DataFrame({prefix + "risk_prob": 1 / (1 + np.exp(-(inputs @ np.asarray(RISK_WEIGHTS))))}, index=features.index)
