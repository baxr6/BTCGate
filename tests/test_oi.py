"""fast OI: causal, what live stores (1h + a day of 5m) scores like full 5m history, sliding start (python -m tests.test_oi)"""

import glob

import numpy as np
import pandas as pd

from btcgate import btcgate_fast_oi

# binance archive metrics (5m open interest), moved +5 min to the api's time stamp
metrics = pd.concat(
  [pd.read_feather(path) for path in sorted(glob.glob("/freqtrade/scratch_test/oi5m/m/SOL_2025-0[1-4].feather"))]
)
snaps = pd.DataFrame(
  {
    "date": pd.to_datetime(metrics.create_time, utc=True) + pd.Timedelta(minutes=5),
    "open_interest": metrics.sum_open_interest.astype(float),
  }
).drop_duplicates("date")
candles = pd.DataFrame({"date": pd.date_range("2025-01-01", "2025-04-30 23:55", freq="5min", tz="UTC")})
full = btcgate_fast_oi(candles, snaps)
oi_z = full["btcgate_f_oi_z"]
warm = candles.date >= candles.date.iloc[0] + pd.Timedelta(days=31)
print(
  f"[oi] z on {oi_z[warm].notna().mean() * 100:.1f}% of warm candles, build flag {full.btcgate_f_oi[warm].mean() * 100:.2f}%"
)
assert oi_z[warm].notna().mean() > 0.95 and (oi_z[warm] > 3).any() and (oi_z[warm] < -3).any()  # signed, both sides

# causal: a candle only sees snapshots up to its own open
rng = np.random.default_rng(5)
bad = 0
for i in rng.integers(int(warm.values.argmax()), len(candles), 25):
  cut_time = candles.date.iloc[i]
  part = btcgate_fast_oi(candles.iloc[: i + 1], snaps[snaps.date <= cut_time])
  bad += not np.isclose(part["btcgate_f_oi_z"].iloc[-1], oi_z.iloc[i], equal_nan=True)
print(f"[oi] causality: {25 - bad}/25 cut points identical")
assert bad == 0

# live stores on-the-hour snapshots for the baseline and 5m only for the last day: same z on that day
day = candles.date.iloc[-1] - pd.Timedelta(days=1)
thin = snaps[(snaps.date >= day - pd.Timedelta(hours=1)) | (snaps.date == snaps.date.dt.floor("1h"))]
live = btcgate_fast_oi(candles, thin)
last_day = candles.date > day
diff = np.nanmax(np.abs(live["btcgate_f_oi_z"][last_day] - oi_z[last_day]))
print(f"[oi] live store (1h + last day of 5m) vs full 5m history, last day: max |z diff| {diff:.2e}")
assert diff < 1e-9 and live["btcgate_f_oi_z"][last_day].notna().all()

# sliding start: drop early history, identical once both are warm
for trimmed in (1, 7, 500):
  first_date = candles.date.iloc[trimmed]
  part = btcgate_fast_oi(candles.iloc[trimmed:], snaps[snaps.date >= first_date])
  both = candles.index[candles.date >= first_date + pd.Timedelta(days=31)]
  max_diff = np.nanmax(np.abs(part.loc[both, "btcgate_f_oi_z"] - oi_z.loc[both]))
  print(f"[oi] sliding start {trimmed}: max |z diff| {max_diff:.2e}")
  assert max_diff < 1e-9
