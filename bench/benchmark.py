"""cost per pair on 800 candles, single core (python -m bench.benchmark)"""

import time
import warnings

import numpy as np
import pandas as pd

from btcgate import RegimeConfig, compute_regime, rolling_hurst_rs
from btcgate.compat import fit_hmm, hmm_filter, hmm_features, bocpd_vol, jump_features

warnings.filterwarnings("ignore")
N_PAIRS, N_BARS = 150, 800


def timeit(fn, reps=5):
  fn()  # warm-up / JIT
  t0 = time.perf_counter()
  for _ in range(reps):
    fn()
  return (time.perf_counter() - t0) / reps


def main():
  df = pd.read_csv("data/btc_daily_coinmetrics.csv", parse_dates=["date"]).set_index("date")
  w = df.iloc[-N_BARS:][["close"]]
  close = w["close"]
  cfg = RegimeConfig(vol_rank_len=365, dd_len=365)
  rows = []

  rows.append(("rule stack: compute_regime (trend+chop+vol+dd+risk)", timeit(lambda: compute_regime(w, cfg))))

  X = hmm_features(close).to_numpy()
  p = fit_hmm(X, n_states=2)
  rows.append(("HMM forward filter, 2 states (params fixed)", timeit(lambda: hmm_filter(X, p))))
  rows.append(("HMM refit (hmmlearn EM), 2 states", timeit(lambda: fit_hmm(X, n_states=2), reps=2)))

  r = np.log(close).diff()
  rows.append(("BOCPD vol-break, max_run=300 (numpy)", timeit(lambda: bocpd_vol(r, max_run=300), reps=2)))

  from jumpmodels.jump import JumpModel

  F = jump_features(close)
  Fz = (F - F.mean()) / F.std()
  jm = JumpModel(n_components=2, jump_penalty=50.0)
  jm.fit(Fz)
  rows.append(("Jump model predict_online (fitted)", timeit(lambda: jm.predict_online(Fz), reps=2)))
  rows.append(
    ("Jump model refit (n_init=10)", timeit(lambda: JumpModel(n_components=2, jump_penalty=50.0).fit(Fz), reps=1))
  )

  rows.append(("Rolling R/S Hurst, window 256 (numba)", timeit(lambda: rolling_hurst_rs(close, 256), reps=2)))

  import statsmodels.api as sm

  rr = (r.dropna() * 100).to_numpy()

  def ms_fit():
    sm.tsa.MarkovRegression(rr, k_regimes=2, switching_variance=True).fit(disp=False)

  rows.append(("statsmodels MarkovRegression fit, 2 regimes", timeit(ms_fit, reps=1)))

  out = pd.DataFrame(rows, columns=["method", "sec_per_pair"])
  out["ms_per_pair"] = (out["sec_per_pair"] * 1e3).round(2)
  out["sec_for_150_pairs"] = (out["sec_per_pair"] * N_PAIRS).round(2)
  out["share_of_5m_cycle"] = (out["sec_for_150_pairs"] / 300).map(lambda x: f"{x:.1%}")
  print(out.drop(columns="sec_per_pair").to_string(index=False))


if __name__ == "__main__":
  main()
