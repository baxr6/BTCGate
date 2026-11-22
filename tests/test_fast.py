"""fast volume layer: same as the tested 5m version, causal, live == backtest on a sliding window (python -m tests.test_fast)"""

import numpy as np
import pandas as pd

from btcgate import btcgate_fast_volume

BINANCE_DIR = "/freqtrade/user_data/data/binance/futures/"
candles_5m = pd.read_feather(BINANCE_DIR + "SOL_USDT_USDT-5m-futures.feather")
candles_15m = pd.read_feather(BINANCE_DIR + "SOL_USDT_USDT-15m-futures.feather")
candles_5m = candles_5m[(candles_5m.date >= "2025-01-01") & (candles_5m.date < "2025-05-01")].reset_index(drop=True)
candles_15m = candles_15m[(candles_15m.date >= "2025-01-01") & (candles_15m.date < "2025-05-01")].reset_index(
  drop=True
)


def reference(df5, days=25, z_high=3.0):
  """the version the overnight test validated: 5m bars only, baseline sampled at the last 5m bar of each 15m window"""
  bars = df5.set_index("date")
  log_vol = np.log(bars["volume"].astype(float).rolling(3, min_periods=3).sum().replace(0, np.nan))
  anchor = (bars.index + pd.Timedelta("5min")).floor("15min") == (bars.index + pd.Timedelta("5min"))
  anchored = log_vol[anchor]
  window = days * 96
  mean = anchored.rolling(window, min_periods=int(window * 0.7)).mean().shift(1).reindex(bars.index, method="ffill")
  std = anchored.rolling(window, min_periods=int(window * 0.7)).std().shift(1).reindex(bars.index, method="ffill")
  zscore = (log_vol - mean) / std
  return zscore.to_numpy(), (zscore >= z_high).to_numpy()


ref_z, ref_flag = reference(candles_5m)
warm = candles_5m.date >= candles_5m.date.iloc[0] + pd.Timedelta(days=26)
sums_15m = (
  candles_5m.set_index("date")["volume"].resample("15min").sum().reset_index()
)  # 15m candles as sums of the 5m ones
exact = btcgate_fast_volume(candles_5m, sums_15m)
max_z_diff = np.nanmax(np.abs(exact["btcgate_f_vol_z"].to_numpy()[warm] - ref_z[warm]))
print(f"[reference] 15m = sum of 5m: max |z diff| {max_z_diff:.2e}")
assert max_z_diff < 1e-9
full = btcgate_fast_volume(candles_5m, candles_15m)
max_z_diff = np.nanmax(np.abs(full["btcgate_f_vol_z"].to_numpy()[warm] - ref_z[warm]))
flag_mismatches = (full["btcgate_f_vol"].to_numpy()[warm] != ref_flag[warm]).sum()
print(
  f"[reference] exchange 15m file: max |z diff| {max_z_diff:.2e}, flag mismatches {flag_mismatches} (exchange rounding)"
)
assert max_z_diff < 1e-2 and flag_mismatches <= 2

# causal: cut the data at a 5m close, only 15m candles closed by then, last row must match the full run
rng = np.random.default_rng(7)
bad = 0
for i in rng.integers(int(warm.argmax()), len(candles_5m), 25):
  t_close = candles_5m.date.iloc[i] + pd.Timedelta("5min")
  part = btcgate_fast_volume(
    candles_5m.iloc[: i + 1], candles_15m[candles_15m.date + pd.Timedelta("15min") <= t_close]
  )
  cut_z, full_z = part["btcgate_f_vol_z"].iloc[-1], full["btcgate_f_vol_z"].iloc[i]
  bad += not (np.isclose(cut_z, full_z, equal_nan=True))
print(f"[causality] {25 - bad}/25 cut points identical")
assert bad == 0

# live bots see a sliding window: trim the start, compare once both are warm
for trimmed in (1, 2, 7, 500):
  first_date = candles_5m.date.iloc[trimmed]
  part = btcgate_fast_volume(
    candles_5m.iloc[trimmed:], candles_15m[candles_15m.date >= first_date.floor("15min") + pd.Timedelta("15min")]
  )
  both = candles_5m.index[candles_5m.date >= first_date + pd.Timedelta(days=26)]
  diff = (full.loc[both, "btcgate_f_vol_z"] - part.loc[both, "btcgate_f_vol_z"]).abs().max()
  mismatches = (full.loc[both, "btcgate_f_vol"] != part.loc[both, "btcgate_f_vol"]).sum()
  print(f"[sliding] trimmed {trimmed} bars: max |diff| {diff:.2e}, flag mismatches {mismatches}")
  assert diff < 1e-6 and mismatches == 0
print(f"fires on {full['btcgate_f_vol'][warm].mean() * 100:.2f} % of bars (overnight test: ~0.4 %)")
