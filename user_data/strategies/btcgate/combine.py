"""switchboard, every module has a switch and the ones on feed the combined outputs"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .regime import (
  RegimeConfig,
  TurbulenceConfig,
  DivergenceConfig,
  btcgate_compute_regime,
  btcgate_compute_turbulence,
  btcgate_compute_divergence,
  WARMUP,
)
from .flow import FlowConfig, btcgate_compute_flow


@dataclass
class BTCGateConfig:
  # module switches
  trend: bool = True  # trend / chop / vol / risk labels (descriptive)
  turbulence: bool = True  # big-move risk (validated)
  divergence: bool = False  # coin vs market (descriptive, needs market=)
  flow_liquidations: bool = False  # experimental direction: needs liq_long / liq_short columns
  flow_crowd: bool = False  # experimental direction: needs gls column
  flow_taker: bool = False  # experimental direction: needs taker_buy_volume column
  # combiner
  direction_enter: float = 0.25  # |score| needed to call a direction
  # per-module settings
  regime: RegimeConfig = field(default_factory=RegimeConfig)
  turb: TurbulenceConfig = field(default_factory=TurbulenceConfig)
  div: DivergenceConfig = field(default_factory=DivergenceConfig)
  flow: FlowConfig = field(default_factory=FlowConfig)


def btcgate_compute_all(
  df: pd.DataFrame, cfg: BTCGateConfig | None = None, market: pd.DataFrame | None = None, prefix: str = "btcgate_"
) -> pd.DataFrame:
  cfg = cfg or BTCGateConfig()
  out = df.copy()
  if cfg.trend:
    out = btcgate_compute_regime(out, cfg.regime, prefix=prefix)
  if cfg.turbulence and "volume" in out.columns:
    out = btcgate_compute_turbulence(out, cfg.turb, prefix=prefix)
  if cfg.divergence and market is not None:
    divergence = btcgate_compute_divergence(out[["close"]], market, cfg.div, prefix=prefix)
    for col in (prefix + "rel_z", prefix + "rel", prefix + "div"):
      out[col] = divergence[col]
  if cfg.flow_liquidations or cfg.flow_crowd or cfg.flow_taker:
    out = btcgate_compute_flow(out, cfg.flow, prefix=prefix)
  out[prefix + "risk_level"] = out[prefix + "turb"] if prefix + "turb" in out.columns else WARMUP

  components = []
  if cfg.flow_liquidations:
    components += [out[prefix + "liq_imb"], np.tanh(out[prefix + "liq_short_z"] / 2.0)]
  if cfg.flow_crowd:
    components.append(-np.tanh(out[prefix + "crowd_z"] / 2.0))
  if cfg.flow_taker:
    components.append(np.tanh(out[prefix + "taker_z"] / 2.0))
  if components:
    table = pd.concat(components, axis=1)
    score = table.mean(axis=1, skipna=True)
    n_sources = table.notna().sum(axis=1)
    direction = np.where(score >= cfg.direction_enter, 1, np.where(score <= -cfg.direction_enter, -1, 0)).astype(
      np.int8
    )
    direction[n_sources.to_numpy() == 0] = WARMUP
    out[prefix + "direction_score"], out[prefix + "direction"], out[prefix + "direction_n"] = (
      score,
      direction,
      n_sources,
    )
  else:
    out[prefix + "direction_score"], out[prefix + "direction"], out[prefix + "direction_n"] = np.nan, WARMUP, 0
  return out
