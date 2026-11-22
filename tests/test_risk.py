"""oi_change + risk_prob: causal (values up to a cut are identical with the later data removed), in range, NaN when an
input is missing. python -m tests.test_risk"""

import numpy as np
import pandas as pd

from btcgate import RISK_WEIGHTS, btcgate_oi_change, btcgate_risk_features, btcgate_risk_prob

rng = np.random.default_rng(3)
n_bars = 45 * 288
dates = pd.date_range("2026-01-01", periods=n_bars, freq="5min", tz="UTC")
candles_5m = pd.DataFrame({"date": dates, "close": 100 * np.exp(np.cumsum(rng.normal(0, 0.002, n_bars))), "volume": rng.gamma(2, 50, n_bars)})
open_interest = pd.DataFrame({"date": dates, "open_interest": 1e6 * np.exp(np.cumsum(rng.normal(0, 0.001, n_bars)))})
candles_15m = candles_5m.set_index("date").resample("15min", label="left", closed="left").agg({"close": "last", "volume": "sum"}).reset_index()

full = btcgate_oi_change(candles_5m, open_interest)
assert full["btcgate_oi_pct"].notna().sum() > 10 * 288, "needs ~30 days, then fills"
for cut in (35 * 288, 40 * 288, n_bars - 1):
  part = btcgate_oi_change(candles_5m.iloc[:cut], open_interest.iloc[:cut])
  full_pct, part_pct = full["btcgate_oi_pct"].to_numpy()[:cut], part["btcgate_oi_pct"].to_numpy()
  assert np.allclose(full_pct, part_pct, equal_nan=True), f"oi_change not causal at {cut}"
pct = full["btcgate_oi_pct"].dropna()
assert pct.between(0, 1).all() and np.allclose(full["btcgate_oi_ext"], 2 * (full["btcgate_oi_pct"] - 0.5).abs(), equal_nan=True)
print("[oi_change] causal at 3 cuts, pct in 0..1, ext = 2|pct - 0.5|: ok")

f_full = btcgate_risk_features(candles_15m)
for cut in (35 * 96, 40 * 96):
  f_part = btcgate_risk_features(candles_15m.iloc[:cut])
  assert np.allclose(f_full[["v1h", "v24h"]].to_numpy()[:cut], f_part[["v1h", "v24h"]].to_numpy(), equal_nan=True), "features not causal"
flat = candles_15m.copy(); flat.loc[2000:2010, "close"] = flat.loc[1999, "close"]  # a dead hour must not give -inf
assert np.isfinite(btcgate_risk_features(flat)["v1h"].dropna()).all()
n_rows = len(f_full)
prob = btcgate_risk_prob(f_full, np.zeros(n_rows), np.zeros(n_rows), np.zeros(n_rows))["btcgate_risk_prob"]
valid = prob.dropna()
assert len(valid) > 0 and valid.between(0, 1).all()
assert np.isnan(btcgate_risk_prob(f_full, np.full(n_rows, np.nan), np.zeros(n_rows), np.zeros(n_rows))["btcgate_risk_prob"]).all()
base = 1 / (1 + np.exp(-RISK_WEIGHTS[0]))
print(f"[risk] causal features, dead hour finite, prob in 0..1, NaN on a missing input; intercept-only {base:.3f}: ok")
