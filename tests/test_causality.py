"""causality + warm-up gates (python -m tests.test_causality)"""

import sys

import numpy as np
import pandas as pd

from btcgate import RegimeConfig, compute_regime
from btcgate.compat import check_causality, check_warmup
from btcgate.compat import fit_hmm, hmm_filter, hmm_features

LABELS = ["regime_trend", "regime_chop", "regime_vol", "regime_risk"]
SCORES = ["regime_trend_z", "regime_er_norm", "regime_vol_pct", "regime_dd"]


def load(path=None) -> pd.DataFrame:
  path = path or "data/btc_daily_coinmetrics.csv"
  df = pd.read_csv(path, parse_dates=["date"]).set_index("date")
  return df[["close"]].dropna()


def main(path=None):
  df = load(path)
  cfg = RegimeConfig()
  regime_fn = lambda frame: compute_regime(frame, cfg)

  checks = check_causality(regime_fn, df, LABELS + SCORES, n_points=25, min_rows=700)
  print(f"[causality] {checks['ok'].mean():.1%} of {len(checks)} checks identical")
  assert checks["ok"].all(), checks[~checks["ok"]]

  warmup = check_warmup(regime_fn, df, LABELS + SCORES, histories=(800, 1200, 2000), n_points=40)
  print("[warm-up] last-row agreement vs full history:\n", warmup.round(6))

  # why smoothed HMM output is look-ahead
  from hmmlearn.hmm import GaussianHMM

  features = hmm_features(df["close"])
  train = features.loc[:"2019-12-31"]
  params = fit_hmm(train.to_numpy(), n_states=2)
  test = features.loc["2020-01-01":]
  filt = hmm_filter(test.to_numpy(), params)[:, -1]  # P(turbulent state)
  model = GaussianHMM(n_components=2, covariance_type="diag", random_state=0)
  model.startprob_, model.transmat_, model.means_ = params.startprob, params.transmat, params.means
  model.covars_ = params.variances
  smooth = model.predict_proba(test.to_numpy())[:, -1]
  # truncation test on the smoothed output at many points
  rng = np.random.default_rng(3)
  diffs_s, diffs_f = [], []
  for cut in rng.choice(np.arange(200, len(test) - 1), size=60, replace=False):
    diffs_s.append(abs(model.predict_proba(test.to_numpy()[: cut + 1])[-1, -1] - smooth[cut]))
    diffs_f.append(abs(hmm_filter(test.to_numpy()[: cut + 1], params)[-1, -1] - filt[cut]))
  diffs_s, diffs_f = np.array(diffs_s), np.array(diffs_f)
  print(f"[hmm] filtered vs smoothed label disagreement over 2020+: {np.mean((filt > 0.5) != (smooth > 0.5)):.1%}")
  print(
    f"[hmm] truncation test, predict_proba (smoothed): max|diff|={diffs_s.max():.3f}, "
    f"share of rows changed >0.05: {np.mean(diffs_s > 0.05):.0%}"
  )
  print(f"[hmm] truncation test, forward filter:           max|diff|={diffs_f.max():.2e}")


if __name__ == "__main__":
  main(sys.argv[1] if len(sys.argv) > 1 else None)
