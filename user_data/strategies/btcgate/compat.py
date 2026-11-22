"""old pre-2.2 names so the research scripts still reproduce, new code uses btcgate_*"""

from functools import partial

from . import regime as _r, validate as _v, flow as _f, combine as _c, stateful as _s

compute_regime = partial(_r.btcgate_compute_regime, prefix="regime_")
compute_turbulence = partial(_r.btcgate_compute_turbulence, prefix="regime_")
compute_divergence = partial(_r.btcgate_compute_divergence, prefix="regime_")
compute_flow = partial(_f.btcgate_compute_flow, prefix="regime_")
compute_all = partial(_c.btcgate_compute_all, prefix="regime_")
label_trades = partial(_v.btcgate_label_trades, label_cols=("regime_trend", "regime_vol", "regime_chop"))
_SAME = {
  _r: "efficiency_ratio funding_per_8h hysteresis_labels kama log_returns required_history_div required_history "
  "rolling_hurst_rs rolling_pct_rank scale_bars trend_zscore variance_ratio",
  _v: "by_era check_causality check_warmup flip_stats forward_frame forward_stats gate_backtest gate_vs_random "
  "lag_summary persistence runs separation_stat separation_test shuffle_runs trade_stats_by_state "
  "turning_point_lag zigzag_pivots",
  _f: "fetch_coinalyze_liquidations load_vision_daily",
  _s: "bocpd_vol fit_hmm hmm_features hmm_filter jump_features jump_model_online",
}
for _mod, _names in _SAME.items():
  for _name in _names.split():
    globals()[_name] = getattr(_mod, "btcgate_" + _name)
