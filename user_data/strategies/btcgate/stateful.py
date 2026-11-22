"""optional stats regime methods (hmm filter, bocpd, jump model), all causal"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

try:
  from numba import njit
except Exception:  # pragma: no cover

  def njit(*args, **kwargs):
    return args[0] if args and callable(args[0]) else (lambda func: func)


# HMM: fit on the past, filter forward only
@dataclass
class HMMParams:
  startprob: np.ndarray
  transmat: np.ndarray
  means: np.ndarray  # (K, F)
  variances: np.ndarray  # (K, F) diagonal
  order: list = field(default_factory=list)  # original state ids sorted calm -> turbulent

  def to_json(self) -> str:
    return json.dumps(
      {key: (value.tolist() if isinstance(value, np.ndarray) else value) for key, value in self.__dict__.items()}
    )

  @staticmethod
  def from_json(text: str) -> "HMMParams":
    data = json.loads(text)
    return HMMParams(
      np.array(data["startprob"]),
      np.array(data["transmat"]),
      np.array(data["means"]),
      np.array(data["variances"]),
      data.get("order", []),
    )


def btcgate_fit_hmm(X: np.ndarray, n_states: int = 2, seed: int = 0, sort_feature: int = 1) -> HMMParams:
  """fit hmm on a past window, states sorted by vol so 0 = calmest"""
  from hmmlearn.hmm import GaussianHMM

  model = GaussianHMM(n_components=n_states, covariance_type="diag", n_iter=200, random_state=seed)
  model.fit(X)
  covars = model.covars_
  variances = np.array([np.diag(covar) for covar in covars]) if covars.ndim == 3 else np.asarray(covars)
  order = list(np.argsort(model.means_[:, sort_feature]))
  return HMMParams(
    startprob=model.startprob_[order],
    transmat=model.transmat_[np.ix_(order, order)],
    means=model.means_[order],
    variances=variances[order],
    order=[int(state) for state in order],
  )


def btcgate_hmm_filter(X: np.ndarray, params: HMMParams) -> np.ndarray:
  """forward filter probs only, causal"""
  X = np.asarray(X, float)
  logB = -0.5 * (  # log emission likelihood per row and state
    np.log(2 * np.pi * params.variances).sum(1)[None, :]
    + (((X[:, None, :] - params.means[None, :, :]) ** 2) / params.variances[None, :, :]).sum(2)
  )
  return btcgate_forward_scaled(logB, np.asarray(params.startprob, float), np.asarray(params.transmat, float))


@njit(cache=True)
def btcgate_forward_scaled(logB, start, A):
  """scaled forward pass: state probabilities given rows <= t, A = transition matrix"""
  n_rows, n_states = logB.shape
  out = np.empty((n_rows, n_states))
  emission = np.exp(logB[0] - logB[0].max())
  alpha = start * emission
  alpha /= alpha.sum()
  out[0] = alpha
  for t in range(1, n_rows):
    emission = np.exp(logB[t] - logB[t].max())
    alpha = (alpha @ A) * emission
    total = alpha.sum()
    if total <= 0 or not np.isfinite(total):
      alpha = np.ones(n_states) / n_states
    else:
      alpha /= total
    out[t] = alpha
  return out


def btcgate_hmm_features(close: pd.Series, vol_len: int = 10) -> pd.DataFrame:
  returns = np.log(close).diff()
  return pd.DataFrame({"r": returns, "logvol": np.log(returns.rolling(vol_len).std())}).dropna()


# BOCPD on standardised returns
def btcgate_bocpd_vol(
  returns: pd.Series,
  hazard_lambda: float = 100.0,
  max_run: int = 300,
  std_len: int = 100,
  alpha0: float = 2.0,
  beta0: float = 2.0,
  recent: int = 5,
) -> pd.DataFrame:
  """online change point probs for return variance (bocpd)"""
  standardised = (returns / returns.rolling(std_len, min_periods=std_len).std().shift(1)).to_numpy(float)
  p_recent, run_map, sigma_rel = btcgate_bocpd_core(
    standardised, 1.0 / hazard_lambda, int(max_run), float(alpha0), float(beta0), int(recent)
  )
  return pd.DataFrame(
    {"bocpd_p_recent": p_recent, "bocpd_run_map": run_map, "bocpd_sigma_rel": sigma_rel}, index=returns.index
  )


@njit(cache=True)
def btcgate_lgamma_vec(values):
  out = np.empty_like(values)
  for i in range(values.shape[0]):
    out[i] = math.lgamma(values[i])
  return out


@njit(cache=True)
def btcgate_bocpd_core(z, hazard, max_run, alpha0, beta0, recent):
  """adams-mackay run-length filter, normal-gamma prior on the variance (alpha, beta per run length)"""
  n_obs = z.shape[0]
  p_recent = np.full(n_obs, np.nan)
  run_map = np.full(n_obs, np.nan)
  sigma_rel = np.full(n_obs, np.nan)
  run_probs = np.zeros(max_run)
  alpha = np.full(max_run, alpha0)
  beta = np.full(max_run, beta0)
  n_runs = 0  # number of active run-length cells
  for t in range(n_obs):
    z_t = z[t]
    if not np.isfinite(z_t):
      continue
    if n_runs == 0:
      run_probs[0] = 1.0
      alpha[0] = alpha0
      beta[0] = beta0
      n_runs = 1
    dof = 2.0 * alpha[:n_runs]
    scale2 = beta[:n_runs] / alpha[:n_runs]
    log_pred = (  # student-t predictive density of z_t per run length
      btcgate_lgamma_vec((dof + 1.0) / 2.0)
      - btcgate_lgamma_vec(dof / 2.0)
      - 0.5 * np.log(dof * np.pi * scale2)
      - (dof + 1.0) / 2.0 * np.log1p(z_t * z_t / (dof * scale2))
    )
    pred = np.exp(log_pred - log_pred.max())
    joint = run_probs[:n_runs] * pred
    changepoint = joint.sum() * hazard
    next_n_runs = min(n_runs + 1, max_run)
    next_probs = np.zeros(max_run)
    next_alpha = np.empty(max_run)
    next_beta = np.empty(max_run)
    next_probs[0] = changepoint
    next_alpha[0] = alpha0
    next_beta[0] = beta0
    for i in range(n_runs):
      j = i + 1
      if j >= max_run:  # fold the tail into the last cell
        j = max_run - 1
        w_old = next_probs[j]
        w_new = joint[i] * (1.0 - hazard)
        total = w_old + w_new
        if total > 0:
          next_alpha[j] = (next_alpha[j] * w_old + (alpha[i] + 0.5) * w_new) / total
          next_beta[j] = (next_beta[j] * w_old + (beta[i] + 0.5 * z_t * z_t) * w_new) / total
        next_probs[j] = total
      else:
        next_probs[j] = joint[i] * (1.0 - hazard)
        next_alpha[j] = alpha[i] + 0.5
        next_beta[j] = beta[i] + 0.5 * z_t * z_t
    total = next_probs[:next_n_runs].sum()
    run_probs = next_probs / total
    alpha, beta, n_runs = next_alpha, next_beta, next_n_runs
    p_recent[t] = run_probs[: min(recent, n_runs)].sum()
    run_map[t] = np.argmax(run_probs[:n_runs])
    variance = 0.0
    for i in range(n_runs):
      if alpha[i] > 1.0:
        variance += run_probs[i] * beta[i] / (alpha[i] - 1.0)
    sigma_rel[t] = np.sqrt(variance)
  return p_recent, run_map, sigma_rel


# Statistical jump model
def btcgate_jump_features(close: pd.Series, spans=(8, 21, 63)) -> pd.DataFrame:
  """ewm return and downside dev features for the jump model"""
  returns = np.log(close).diff()
  downside = returns.clip(upper=0)
  features = {}
  for span in spans:
    features[f"ret_{span}"] = returns.ewm(halflife=span).mean()
    features[f"dd_{span}"] = np.log(np.sqrt((downside**2).ewm(halflife=span).mean()) + 1e-12)
  return pd.DataFrame(features).dropna()


def btcgate_jump_model_online(
  train: pd.DataFrame,
  test: pd.DataFrame,
  jump_penalty: float = 50.0,
  n_components: int = 2,
  train_ret: pd.Series | None = None,
):
  """fit jump model on train, label test online"""
  from jumpmodels.jump import JumpModel

  train_mean, train_std = train.mean(), train.std()
  model = JumpModel(n_components=n_components, jump_penalty=jump_penalty, cont=False)
  model.fit((train - train_mean) / train_std, ret_ser=train_ret, sort_by="cumret" if train_ret is not None else "vol")
  return model, model.predict_online((test - train_mean) / train_std)
