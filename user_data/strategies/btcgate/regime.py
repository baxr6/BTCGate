"""causal market regime labels for crypto ohlcv, row t only uses rows <= t"""

from __future__ import annotations

from dataclasses import dataclass, asdict
import math

import numpy as np
import pandas as pd

try:  # optional acceleration, pure-Python fallback is fine for <= 800 bars
  from numba import njit
except Exception:  # pragma: no cover

  def njit(*args, **kwargs):
    if args and callable(args[0]):
      return args[0]
    return lambda func: func


WARMUP = -9

TREND_LABELS = {-1: "bear", 0: "neutral", 1: "bull"}
CHOP_LABELS = {0: "choppy", 1: "mixed", 2: "trending"}
VOL_LABELS = {0: "low", 1: "mid", 2: "high"}
CROWD_LABELS = {-1: "crowded_short", 0: "neutral", 1: "crowded_long"}
RISK_LABELS = {0: "calm_uptrend", 1: "volatile_uptrend", 2: "range", 3: "slow_bleed", 4: "stress"}

BARS_PER_DAY = {
  "1m": 1440,
  "5m": 288,
  "15m": 96,
  "30m": 48,
  "1h": 24,
  "2h": 12,
  "4h": 6,
  "6h": 4,
  "8h": 3,
  "12h": 2,
  "1d": 1,
  "3d": 1 / 3,
  "1w": 1 / 7,
}


@dataclass
class RegimeConfig:
  """all windows are in bars of the frame you pass in"""

  timeframe: str = "1d"
  # trend axis
  trend_method: str = "ema"  # "ema" | "kama" | "binary_ema" (close vs EMA, no neutral)
  trend_len: int = 200
  trend_sigma_len: int = 100  # window for sigma_bar used to normalise the gap
  trend_enter: float = 0.5  # enter bull when z > +enter, bear when z < -enter
  trend_exit: float = 0.0  # leave bull when z < +exit, leave bear when z > -exit
  trend_confirm: int = 1
  trend_lockout: int = 0
  kama_fast: int = 2
  kama_slow: int = 30
  kama_er_len: int = 10
  # chop / trend-quality axis
  chop_len: int = 20
  chop_trend_enter: float = 1.70  # ~top quartile of er_norm under a random walk
  chop_trend_exit: float = 1.45
  chop_chop_enter: float = 0.50  # ~bottom quartile under a random walk
  chop_chop_exit: float = 0.65
  chop_confirm: int = 1
  chop_lockout: int = 0
  # volatility axis
  vol_len: int = 20
  vol_rank_len: int = 365
  vol_lo: float = 1 / 3
  vol_hi: float = 2 / 3
  vol_band: float = 0.05  # hysteresis half-width in percentile units
  vol_confirm: int = 1
  vol_lockout: int = 0
  # drawdown / risk
  dd_len: int = 365  # rolling-max window for drawdown
  dd_ref_len: int = 20  # drawdown measured in units of sigma_bar*sqrt(dd_ref_len)
  dd_stress: float = 2.0  # stress if drawdown deeper than this many units (and vol high)
  # crowding (optional)
  crowd_col: str = "funding_rate"  # annualise / normalise per hour before passing in
  crowd_rank_len: int = 270  # e.g. 90 days of 8h funding, or bars if forward-filled
  crowd_hi: float = 0.90
  crowd_lo: float = 0.10

  def to_dict(self) -> dict:
    return asdict(self)


def btcgate_required_history(cfg: RegimeConfig) -> int:
  """min bars before labels, ~3x the ema span so the seed washes out"""
  if cfg.trend_method in ("ema", "binary_ema"):
    trend_bars = 3 * cfg.trend_len
  else:
    trend_bars = 3 * cfg.kama_slow + cfg.kama_er_len
  return int(
    max(
      trend_bars,
      cfg.trend_sigma_len + 1,
      cfg.chop_len + 1,
      cfg.vol_len + cfg.vol_rank_len,
      cfg.dd_len,
      cfg.dd_ref_len + 1,
    )
  )


def btcgate_scale_bars(days: float, timeframe: str) -> int:
  """days to bars for a timeframe"""
  return max(1, int(round(days * BARS_PER_DAY[timeframe])))


# primitive, causal indicators
def btcgate_log_returns(close: pd.Series) -> pd.Series:
  return np.log(close).diff()


def btcgate_efficiency_ratio(close: pd.Series, window: int) -> pd.Series:
  """kaufman efficiency ratio on log prices: net move / total path, 1 = straight line"""
  log_close = np.log(close)
  net_move = log_close.diff(window).abs()
  path_length = log_close.diff().abs().rolling(window, min_periods=window).sum()
  return (net_move / path_length).clip(0, 1)


def btcgate_kama(close: pd.Series, er_len: int = 10, fast: int = 2, slow: int = 30) -> pd.Series:
  efficiency = btcgate_efficiency_ratio(close, er_len).fillna(0.0).to_numpy()
  fast_sc, slow_sc = 2 / (fast + 1), 2 / (slow + 1)  # smoothing constants
  alpha = (efficiency * (fast_sc - slow_sc) + slow_sc) ** 2
  return pd.Series(btcgate_kama_loop(close.to_numpy(float), alpha), index=close.index)


@njit(cache=True)
def btcgate_kama_loop(close, alpha):
  out = np.empty_like(close)
  out[0] = close[0]
  for i in range(1, close.shape[0]):
    out[i] = out[i - 1] + alpha[i] * (close[i] - out[i - 1])
  return out


def btcgate_trend_zscore(close: pd.Series, cfg: RegimeConfig) -> pd.Series:
  """vol normalised distance from the ema / kama baseline"""
  if cfg.trend_method == "kama":
    baseline = btcgate_kama(close, cfg.kama_er_len, cfg.kama_fast, cfg.kama_slow)
    n_eff = cfg.kama_slow  # conservative normaliser for KAMA
  else:
    baseline = close.ewm(span=cfg.trend_len, adjust=False).mean()
    n_eff = cfg.trend_len
  sigma_bar = btcgate_log_returns(close).rolling(cfg.trend_sigma_len, min_periods=cfg.trend_sigma_len).std()
  return np.log(close / baseline) / (sigma_bar * math.sqrt(n_eff) / 2.0)


def btcgate_rolling_pct_rank(series: pd.Series, window: int) -> pd.Series:
  """share of the trailing window <= current value"""
  values = series.to_numpy(float)
  out = np.full(values.shape, np.nan)
  if values.shape[0] >= window:
    windows = np.lib.stride_tricks.sliding_window_view(values, window)
    current = windows[:, -1:]
    complete = ~np.isnan(windows).any(axis=1)
    pct = (windows <= current).mean(axis=1)
    pct[~complete] = np.nan
    out[window - 1 :] = pct
  return pd.Series(out, index=series.index)


def btcgate_variance_ratio(close: pd.Series, q: int, window: int) -> pd.Series:
  """rolling variance ratio, >1 trending, <1 mean reverting"""
  returns = btcgate_log_returns(close)
  returns_q = returns.rolling(q, min_periods=q).sum()  # q-bar returns (lo-mackinlay notation)
  return returns_q.rolling(window - q + 1).var() / (q * returns.rolling(window).var())


@njit(cache=True)
def btcgate_rs_hurst_window(returns):
  """hurst exponent = slope of log(mean rescaled range) vs log(chunk size)"""
  n_obs = returns.shape[0]
  sizes = []
  size = 8
  while size <= n_obs // 2:
    sizes.append(size)
    size *= 2
  if len(sizes) < 3:
    return np.nan
  log_size = np.empty(len(sizes))
  log_rs = np.empty(len(sizes))
  for k in range(len(sizes)):
    size = sizes[k]
    rs_sum = 0.0
    n_valid = 0
    for chunk in range(n_obs // size):
      segment = returns[chunk * size : (chunk + 1) * size]
      cum_dev = np.cumsum(segment - segment.mean())
      value_range = cum_dev.max() - cum_dev.min()
      std = segment.std()
      if std > 0:
        rs_sum += value_range / std
        n_valid += 1
    if n_valid == 0:
      return np.nan
    log_size[k] = np.log(size)
    log_rs[k] = np.log(rs_sum / n_valid)
  mean_x, mean_y = log_size.mean(), log_rs.mean()
  return ((log_size - mean_x) * (log_rs - mean_y)).sum() / ((log_size - mean_x) ** 2).sum()


def btcgate_rolling_hurst_rs(close: pd.Series, window: int = 256) -> pd.Series:
  """rolling r/s hurst, research only, noisy under ~500 bars"""
  returns = btcgate_log_returns(close).to_numpy(float)
  out = np.full(returns.shape, np.nan)
  for t in range(window, returns.shape[0]):
    segment = returns[t - window + 1 : t + 1]
    if not np.isnan(segment).any():
      out[t] = btcgate_rs_hurst_window(segment)
  return pd.Series(out, index=close.index)


# causal stabilisation
@njit(cache=True)
def btcgate_hysteresis_loop(values, up_enter, up_exit, down_enter, down_exit, confirm, lockout, allow_neutral):
  n_obs = values.shape[0]
  out = np.empty(n_obs, dtype=np.int8)
  state = 0
  pending = 0  # state waiting for confirmation
  streak = 0  # bars in a row proposing `pending`
  hold = 0  # lock-out bars left after a switch
  started = False
  for i in range(n_obs):
    value = values[i]
    if np.isnan(value):
      out[i] = WARMUP if not started else state
      continue
    if not started:  # deterministic seed from the first valid bar
      started = True
      if value > up_enter:
        state = 1
      elif value < down_enter:
        state = -1
      elif allow_neutral:
        state = 0
      else:
        state = 1 if value >= 0 else -1
      out[i] = state
      continue
    # proposal given current state
    if allow_neutral:
      if state == 1:
        proposed = 1 if value >= up_exit else (-1 if value < down_enter else 0)
      elif state == -1:
        proposed = -1 if value <= down_exit else (1 if value > up_enter else 0)
      else:
        proposed = 1 if value > up_enter else (-1 if value < down_enter else 0)
    else:
      if state == 1:
        proposed = 1 if value >= up_exit else -1
      else:
        proposed = -1 if value <= down_exit else 1
    if hold > 0:
      hold -= 1
      pending = 0
      streak = 0
    elif proposed != state:
      if proposed == pending:
        streak += 1
      else:
        pending = proposed
        streak = 1
      if streak >= confirm:
        state = proposed
        pending = 0
        streak = 0
        hold = lockout
    else:
      pending = 0
      streak = 0
    out[i] = state
  return out


def btcgate_hysteresis_labels(
  series: pd.Series,
  up_enter: float,
  up_exit: float,
  down_enter: float,
  down_exit: float,
  confirm: int = 1,
  lockout: int = 0,
  allow_neutral: bool = True,
) -> pd.Series:
  """causal state machine with hysteresis, confirm and lock-out"""
  return pd.Series(
    btcgate_hysteresis_loop(
      series.to_numpy(float),
      up_enter,
      up_exit,
      down_enter,
      down_exit,
      int(confirm),
      int(lockout),
      bool(allow_neutral),
    ),
    index=series.index,
    dtype="int8",
  )


# main entry point
def btcgate_compute_regime(
  df: pd.DataFrame, cfg: RegimeConfig | None = None, prefix: str = "btcgate_"
) -> pd.DataFrame:
  """df + regime scores and labels, needs close (funding optional)"""
  cfg = cfg or RegimeConfig()
  out = df.copy()
  close = out["close"].astype(float)
  sigma = btcgate_log_returns(close).rolling(cfg.vol_len, min_periods=cfg.vol_len).std()

  # trend
  trend_z = btcgate_trend_zscore(close, cfg)
  if cfg.trend_method == "binary_ema":
    trend = btcgate_hysteresis_labels(
      trend_z,
      cfg.trend_exit,
      cfg.trend_exit,
      -cfg.trend_exit,
      -cfg.trend_exit,
      cfg.trend_confirm,
      cfg.trend_lockout,
      allow_neutral=False,
    )
  else:
    trend = btcgate_hysteresis_labels(
      trend_z,
      cfg.trend_enter,
      cfg.trend_exit,
      -cfg.trend_enter,
      -cfg.trend_exit,
      cfg.trend_confirm,
      cfg.trend_lockout,
      allow_neutral=True,
    )

  # chop / trend quality
  er_norm = btcgate_efficiency_ratio(close, cfg.chop_len) * math.sqrt(cfg.chop_len)
  # map onto the generic machine: +1 trending, -1 choppy, 0 mixed
  chop_raw = btcgate_hysteresis_labels(
    er_norm - 1.0,
    cfg.chop_trend_enter - 1.0,
    cfg.chop_trend_exit - 1.0,
    cfg.chop_chop_enter - 1.0,
    cfg.chop_chop_exit - 1.0,
    cfg.chop_confirm,
    cfg.chop_lockout,
    allow_neutral=True,
  )
  chop = chop_raw.where(chop_raw == WARMUP, chop_raw + 1).astype("int8")  # -> 0/1/2

  # volatility
  vol_pct = btcgate_rolling_pct_rank(sigma, cfg.vol_rank_len)
  vol_mid = (cfg.vol_lo + cfg.vol_hi) / 2
  vol_raw = btcgate_hysteresis_labels(
    vol_pct - vol_mid,
    cfg.vol_hi - vol_mid + cfg.vol_band,
    cfg.vol_hi - vol_mid - cfg.vol_band,
    cfg.vol_lo - vol_mid - cfg.vol_band,
    cfg.vol_lo - vol_mid + cfg.vol_band,
    cfg.vol_confirm,
    cfg.vol_lockout,
    allow_neutral=True,
  )
  vol = vol_raw.where(vol_raw == WARMUP, vol_raw + 1).astype("int8")  # -> 0/1/2

  # drawdown
  rolling_max = close.rolling(cfg.dd_len, min_periods=cfg.dd_len).max()
  drawdown = close / rolling_max - 1.0
  dd_units = drawdown / (sigma * math.sqrt(cfg.dd_ref_len))

  # risk composite
  trend_now, vol_now = trend.to_numpy(), vol.to_numpy()
  deep = (dd_units < -cfg.dd_stress).to_numpy()
  risk = np.full(len(out), 2, dtype=np.int8)  # range / transition
  risk[(trend_now == 1) & (vol_now < 2)] = 0
  risk[(trend_now == 1) & (vol_now == 2)] = 1
  risk[(trend_now == -1) & (vol_now < 2)] = 3
  risk[(vol_now == 2) & ((trend_now == -1) | deep)] = 4

  # crowding (optional)
  if cfg.crowd_col in out.columns:
    crowd_pct = btcgate_rolling_pct_rank(out[cfg.crowd_col].astype(float), cfg.crowd_rank_len)
    crowd = pd.Series(
      np.where(crowd_pct >= cfg.crowd_hi, 1, np.where(crowd_pct <= cfg.crowd_lo, -1, 0)), index=out.index
    ).astype("int8")
    crowd[crowd_pct.isna()] = WARMUP
    out[prefix + "crowd_pct"] = crowd_pct
    out[prefix + "crowd"] = crowd

  # warm-up mask
  warm = np.arange(len(out)) < btcgate_required_history(cfg) - 1
  for col, labels in (("trend", trend), ("chop", chop), ("vol", vol)):
    labels = labels.copy()
    labels[warm] = WARMUP
    out[prefix + col] = labels.astype("int8")
  risk[warm | (out[prefix + "trend"] == WARMUP).to_numpy() | (out[prefix + "vol"] == WARMUP).to_numpy()] = WARMUP
  out[prefix + "risk"] = risk
  out[prefix + "trend_z"] = trend_z
  out[prefix + "er_norm"] = er_norm
  out[prefix + "vol_sigma"] = sigma
  out[prefix + "vol_pct"] = vol_pct
  out[prefix + "dd"] = drawdown
  out[prefix + "dd_units"] = dd_units
  return out


LABEL_COLUMNS = ("btcgate_trend", "btcgate_chop", "btcgate_vol", "btcgate_risk")
SCORE_COLUMNS = (
  "btcgate_trend_z",
  "btcgate_er_norm",
  "btcgate_vol_sigma",
  "btcgate_vol_pct",
  "btcgate_dd",
  "btcgate_dd_units",
)


# coin-vs-market divergence axis
DIV_LABELS = {-2: "coin_down_market_up", -1: "coin_weaker", 0: "in_line", 1: "coin_stronger", 2: "coin_up_market_down"}


@dataclass
class DivergenceConfig:
  """coin strength vs the market (e.g. btc), windows in bars"""

  rel_len: int = 50  # EMA span on the coin/market price ratio
  rel_sigma_len: int = 100  # window for the ratio's per-bar sigma (normaliser)
  rel_enter: float = 0.5  # same z units as the trend axis
  rel_exit: float = 0.0
  rel_confirm: int = 1
  rel_lockout: int = 0

  def to_dict(self) -> dict:
    return asdict(self)


def btcgate_required_history_div(div_cfg: DivergenceConfig, cfg: RegimeConfig | None = None) -> int:
  """bars before the relative strength label exists"""
  return int(max(3 * div_cfg.rel_len, div_cfg.rel_sigma_len + 1))


def btcgate_compute_divergence(
  coin: pd.DataFrame,
  market: pd.DataFrame,
  div_cfg: DivergenceConfig | None = None,
  cfg: RegimeConfig | None = None,
  prefix: str = "btcgate_",
) -> pd.DataFrame:
  """coin vs market divergence, same timeframe, close only"""
  div_cfg = div_cfg or DivergenceConfig()
  cfg = cfg or RegimeConfig()
  index = coin.index
  market_close = market["close"].astype(float).reindex(index)
  coin_close = coin["close"].astype(float)
  ratio = coin_close / market_close
  has_ratio = ratio.notna()
  ratio_cfg = RegimeConfig(trend_len=div_cfg.rel_len, trend_sigma_len=div_cfg.rel_sigma_len)
  rel_z = pd.Series(np.nan, index=index)
  rel_z[has_ratio] = btcgate_trend_zscore(ratio[has_ratio], ratio_cfg)
  rel = pd.Series(WARMUP, index=index, dtype="int8")
  rel[has_ratio] = btcgate_hysteresis_labels(
    rel_z[has_ratio],
    div_cfg.rel_enter,
    div_cfg.rel_exit,
    -div_cfg.rel_enter,
    -div_cfg.rel_exit,
    div_cfg.rel_confirm,
    div_cfg.rel_lockout,
    allow_neutral=True,
  ).to_numpy()
  warm = np.zeros(len(index), bool)
  ratio_rows = np.flatnonzero(has_ratio.to_numpy())
  if len(ratio_rows):
    warm[: ratio_rows[0] + btcgate_required_history_div(div_cfg) - 1] = True
  rel[warm | ~has_ratio.to_numpy()] = WARMUP

  coin_trend = btcgate_compute_regime(coin[["close"]], cfg, prefix=prefix)[prefix + "trend"]
  market_trend = (
    btcgate_compute_regime(market[["close"]], cfg, prefix=prefix)[prefix + "trend"]
    .reindex(index)
    .fillna(WARMUP)
    .astype("int8")
  )
  div = rel.copy()
  both = (coin_trend != WARMUP) & (market_trend != WARMUP) & (rel != WARMUP)
  div[both & (coin_trend == -1) & (market_trend == 1)] = -2
  div[both & (coin_trend == 1) & (market_trend == -1)] = 2

  out = coin.copy()
  out[prefix + "rel_z"] = rel_z
  out[prefix + "rel"] = rel.astype("int8")
  out[prefix + "div"] = div.astype("int8")
  out[prefix + "coin_trend"] = coin_trend.astype("int8")
  out[prefix + "market_trend"] = market_trend.astype("int8")
  return out


# turbulence axis
TURB_LABELS = {0: "normal", 1: "elevated", 2: "high"}


@dataclass
class TurbulenceConfig:
  """big move risk from relative volume + funding, per coin, needs min_days history"""

  min_days: int = 60
  vol_len: int = 30  # volume baseline window (bars)
  vol_warn: float = 1.0  # log-volume z vs own baseline
  vol_high: float = 2.0
  fund_col: str = "funding_8h"  # funding in % per 8h equivalent (see btcgate_funding_per_8h)
  fund_len: int = 60  # funding baseline window (bars): robust median / MAD
  fund_mad_floor: float = 0.001  # % per 8h, stops flat base-rate funding dividing by ~0
  fund_warn: float = 2.0
  fund_high: float = 3.0

  def to_dict(self) -> dict:
    return asdict(self)


def btcgate_funding_series(funding: pd.DataFrame) -> pd.Series:
  """funding per settlement, handles funding_rate / open / both"""
  cols = [col for col in ("funding_rate", "open") if col in funding.columns]
  rates = funding[cols[0]].astype(float)
  for col in cols[1:]:
    rates = rates.fillna(funding[col].astype(float))
  rates.index = pd.DatetimeIndex(funding["date"])
  return rates[~rates.index.duplicated(keep="last")].sort_index()


def btcgate_funding_per_8h(funding: pd.DataFrame, index: pd.DatetimeIndex, bar_hours: float = 24.0) -> pd.Series:
  """funding summed per bar as % per 8h, any venue interval"""
  rates = btcgate_funding_series(funding)
  per_bar = rates.resample(pd.Timedelta(hours=bar_hours)).sum(min_count=1)
  return (per_bar * 100.0 * 8.0 / bar_hours).reindex(index)


def btcgate_turbulence_levels(vol_z: pd.Series, fund_z: pd.Series, cfg: TurbulenceConfig) -> np.ndarray:
  """0 normal / 1 elevated / 2 high from the volume and funding z (missing z never raises the level)"""
  vol_z, fund_z = vol_z.fillna(-np.inf), fund_z.fillna(-np.inf)
  high = (vol_z >= cfg.vol_high) | (fund_z >= cfg.fund_high)
  warn = (vol_z >= cfg.vol_warn) | (fund_z >= cfg.fund_warn)
  return np.where(high, 2, np.where(warn, 1, 0)).astype(np.int8)


def btcgate_compute_turbulence_rolling(
  df: pd.DataFrame,
  funding: pd.DataFrame | None = None,
  cfg: TurbulenceConfig | None = None,
  window: int = 24,
  prefix: str = "btcgate_r_",
  max_settle_gap: int = 8,
) -> pd.DataFrame:
  """rolling 24h turbulence, recomputed every closed 1h candle"""
  cfg = cfg or TurbulenceConfig()
  out = df.copy()
  log_volume = np.log(out["volume"].astype(float).rolling(window, min_periods=window).sum().replace(0, np.nan))
  baseline = log_volume.shift(window).rolling(
    cfg.vol_len * window, min_periods=min(cfg.min_days, cfg.vol_len) * window
  )
  vol_z = (log_volume - baseline.mean()) / baseline.std()
  fund_z = pd.Series(np.nan, index=out.index)
  if funding is not None and len(funding):
    hourly = btcgate_funding_series(funding).resample("1h").sum(min_count=1)
    hourly = hourly[hourly.index <= out.index[-1]]
    if hourly.notna().any():
      # funding z on its own hourly timeline so live scores like a backtest
      timeline = pd.date_range(min(hourly.index[0], out.index[0]), out.index[-1], freq="1h")
      hourly = hourly.reindex(timeline).loc[hourly.first_valid_index() :]
      # no settlement = 0 only near a known one, longer gaps stay NaN
      covered = hourly.notna().astype(float).where(hourly.notna()).ffill(limit=max_settle_gap).notna()
      hourly = hourly.fillna(0.0).where(covered)
      funding_8h = hourly.rolling(window, min_periods=window).sum() * 100.0 * 8.0 / window  # % per 8h over the window
      min_rows = min(cfg.min_days, cfg.fund_len) * window
      median = funding_8h.shift(window).rolling(cfg.fund_len * window, min_periods=min_rows).median()
      abs_dev = (funding_8h - median).abs().shift(window)
      mad = (abs_dev.rolling(cfg.fund_len * window, min_periods=min_rows).median() * 1.4826).clip(
        lower=cfg.fund_mad_floor
      )
      fund_z = ((funding_8h - median) / mad).reindex(out.index)
  turb = btcgate_turbulence_levels(vol_z, fund_z, cfg)
  warm = (np.arange(len(out)) < cfg.min_days * window) | vol_z.isna().to_numpy()
  turb[warm] = WARMUP
  out[prefix + "vol_z"] = vol_z
  out[prefix + "fund_z"] = fund_z
  out[prefix + "turb"] = turb
  return out


def btcgate_compute_turbulence(
  df: pd.DataFrame, cfg: TurbulenceConfig | None = None, prefix: str = "btcgate_"
) -> pd.DataFrame:
  """turbulence 0/1/2 (-9 warm-up), risk of a big move either way not direction"""
  cfg = cfg or TurbulenceConfig()
  out = df.copy()
  log_volume = np.log(out["volume"].astype(float).replace(0, np.nan))
  baseline = log_volume.rolling(cfg.vol_len, min_periods=min(cfg.min_days, cfg.vol_len))
  vol_z = (log_volume - baseline.mean().shift(1)) / baseline.std().shift(1)
  if cfg.fund_col in out.columns:
    funding_8h = out[cfg.fund_col].astype(float)
    min_rows = min(cfg.min_days, cfg.fund_len)
    median = funding_8h.rolling(cfg.fund_len, min_periods=min_rows).median().shift(1)
    abs_dev = (funding_8h - median).abs()
    mad = (abs_dev.rolling(cfg.fund_len, min_periods=min_rows).median().shift(1) * 1.4826).clip(
      lower=cfg.fund_mad_floor
    )
    fund_z = (funding_8h - median) / mad
  else:
    fund_z = pd.Series(np.nan, index=out.index)
  turb = btcgate_turbulence_levels(vol_z, fund_z, cfg)
  warm = (np.arange(len(out)) < cfg.min_days) | vol_z.isna().to_numpy()
  turb[warm] = WARMUP
  out[prefix + "vol_z"] = vol_z
  out[prefix + "fund_z"] = fund_z
  out[prefix + "turb"] = turb
  return out
