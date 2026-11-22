"""demo on free daily closes, writes results/demo (python -m examples.run_demo)"""

import os
import warnings

import numpy as np
import pandas as pd

from btcgate import RegimeConfig, compute_regime, WARMUP
from btcgate.validate import DEFAULT_ERAS
from btcgate.compat import (
  by_era,
  flip_stats,
  forward_frame,
  forward_stats,
  gate_backtest,
  gate_vs_random,
  lag_summary,
  persistence,
  separation_test,
  turning_point_lag,
)

warnings.filterwarnings("ignore")
OUT = "results/demo"
os.makedirs(OUT, exist_ok=True)
START = "2013-01-01"


def load(sym):
  daily = pd.read_csv(f"data/{sym}_daily_coinmetrics.csv", parse_dates=["date"]).set_index("date")
  return daily[["close"]].dropna()


def trend_variants():
  return {
    "EMA200 binary (close>EMA)": RegimeConfig(trend_method="binary_ema"),
    "EMA200 z-hyst (0.5/0.0)": RegimeConfig(),
    "EMA200 z-hyst + confirm3": RegimeConfig(trend_confirm=3),
    "EMA100 z-hyst (0.5/0.0)": RegimeConfig(trend_len=100),
    "KAMA(10,2,30) z-hyst": RegimeConfig(trend_method="kama"),
  }


def trend_block(close, cfg, name, forward, n_sims=400):
  regime = compute_regime(close.to_frame(), cfg)
  trend = regime["regime_trend"].loc[START:]
  fwd = forward.loc[START:]
  flips = flip_stats(trend, 365)
  lag30 = lag_summary(turning_point_lag(trend, close.loc[START:], threshold=0.30))
  lag50 = lag_summary(turning_point_lag(trend, close.loc[START:], threshold=0.50))
  sep = separation_test(trend, fwd["fret_30"], 1, -1, n_sims=n_sims)
  gate = gate_vs_random(close.loc[START:], trend, on_states=(1,), n_sims=200)
  return {
    "method": name,
    **{key: round(value, 2) for key, value in flips.items() if key != "years"},
    "lag30_med": lag30["median_lag"],
    "turns30_needed/det": f"{lag30['needed_flip']}/{lag30['detected']}",
    "lag50_med": lag50["median_lag"],
    "turns50_needed/det": f"{lag50['needed_flip']}/{lag50['detected']}",
    "fret30_bull_minus_bear": round(sep["observed"], 4),
    "rand_p95": round(sep["random_p95"], 4),
    "p_vs_random": round(sep["p_value"], 3),
    "gate_sharpe": round(gate["sharpe"], 2),
    "gate_maxdd": round(gate["max_dd_log"], 2),
    "sharpe_pct_vs_rand": round(gate["sharpe_pctile_vs_random"], 2),
    "maxdd_pct_vs_rand": round(gate["maxdd_pctile_vs_random"], 2),
  }, regime


def main():
  btc = load("btc")["close"]
  forward = forward_frame(btc, horizons=(1, 3, 7, 30), adverse=-0.10)

  # A. trend axis
  rows, regimes = [], {}
  for name, cfg in trend_variants().items():
    row, regime = trend_block(btc, cfg, name, forward)
    rows.append(row)
    regimes[name] = regime
  always_in = pd.Series(1, index=btc.loc[START:].index)
  hold = gate_backtest(btc.loc[START:], always_in, on_states=(1,))
  rows.append(
    {
      "method": "buy & hold (reference)",
      "gate_sharpe": round(hold["sharpe"], 2),
      "gate_maxdd": round(hold["max_dd_log"], 2),
    }
  )
  table_a = pd.DataFrame(rows)
  print("\n=== A. BTC trend axis, 2013-2026 (daily) ===")
  print(table_a.to_string(index=False))
  table_a.to_csv(f"{OUT}/A_btc_trend_methods.csv", index=False)

  # per-era separation for the default trend label
  base = regimes["EMA200 z-hyst (0.5/0.0)"]
  trend = base["regime_trend"].loc[START:]
  era = by_era(trend.index)
  era_rows = []
  for era_name in DEFAULT_ERAS:
    in_era = era == era_name
    if in_era.sum() < 120:
      continue
    sep = separation_test(trend[in_era], forward["fret_30"].loc[START:][in_era], 1, -1, n_sims=300)
    flips = flip_stats(trend[in_era], 365)
    era_rows.append(
      {
        "era": era_name,
        "bull_share": round((trend[in_era] == 1).mean(), 2),
        "bear_share": round((trend[in_era] == -1).mean(), 2),
        "flips_per_year": round(flips["flips_per_year"], 1),
        "fret30_bull_minus_bear": round(sep["observed"], 3),
        "p_vs_random": round(sep["p_value"], 3),
      }
    )
  table_a2 = pd.DataFrame(era_rows)
  print("\n=== A2. EMA200 z-hysteresis by era ===")
  print(table_a2.to_string(index=False))
  table_a2.to_csv(f"{OUT}/A2_btc_trend_by_era.csv", index=False)

  # B. volatility axis
  vol = base["regime_vol"].loc[START:]
  fwd = forward.loc[START:]
  table_b = forward_stats(vol, fwd[["fret_30", "fvol_7", "fvol_30", "fadverse_30"]])[
    ["n", "share", "fret_30_mean", "fvol_7_mean", "fvol_30_mean", "fadverse_30_mean"]
  ].round(4)
  sep_vol = separation_test(vol, fwd["fvol_30"], 2, 0, n_sims=400)
  sep_adverse = separation_test(vol, fwd["fadverse_30"], 2, 0, n_sims=400)
  print("\n=== B. BTC vol terciles (0 low / 1 mid / 2 high) ===")
  print(table_b.to_string())
  print(
    f"fwd 30d vol high-low: {sep_vol['observed']:.4f} "
    f"(random p95 {sep_vol['random_p95']:.4f}, p={sep_vol['p_value']:.3f})"
  )
  print(
    f"P(-10% within 30d) high-low: {sep_adverse['observed']:.3f} "
    f"(random p95 {sep_adverse['random_p95']:.3f}, p={sep_adverse['p_value']:.3f})"
  )
  print("persistence:\n", persistence(vol).round(3).to_string())
  table_b.to_csv(f"{OUT}/B_btc_vol_states.csv")

  # C. chop axis
  chop = base["regime_chop"].loc[START:]
  log_close = np.log(btc.loc[START:])
  path_ahead = log_close.diff().abs()[::-1].rolling(20).sum()[::-1].shift(-1)
  er_fwd = ((log_close.shift(-20) - log_close).abs() / path_ahead) * np.sqrt(20)
  momentum = np.sign(log_close - log_close.shift(20))  # 20-day time-series momentum sign
  tf_pnl_30 = momentum * (log_close.shift(-30) - log_close)  # next-30d P&L of that sign
  table_c = (
    pd.DataFrame(
      {
        "n": chop[chop != WARMUP].value_counts().sort_index(),
        "fwd_er_norm_20": er_fwd.groupby(chop).mean(),
        "fwd30_trend_rule_pnl": tf_pnl_30.groupby(chop).mean(),
      }
    )
    .drop(index=WARMUP, errors="ignore")
    .round(4)
  )
  sep_er = separation_test(chop, er_fwd, 2, 0, n_sims=400)
  sep_pnl = separation_test(chop, tf_pnl_30, 2, 0, n_sims=400)
  print("\n=== C. BTC chop axis (0 choppy / 1 mixed / 2 trending), ER_norm(20) ===")
  print(table_c.to_string())
  print(
    f"fwd ER_norm trending-choppy: {sep_er['observed']:.3f} "
    f"(random p95 {sep_er['random_p95']:.3f}, p={sep_er['p_value']:.3f})"
  )
  print(
    f"fwd 30d trend-rule P&L trending-choppy: {sep_pnl['observed']:.4f} "
    f"(random p95 {sep_pnl['random_p95']:.4f}, p={sep_pnl['p_value']:.3f})"
  )
  print("persistence:\n", persistence(chop).round(3).to_string())
  table_c.to_csv(f"{OUT}/C_btc_chop_states.csv")
  vol_era = by_era(vol.index)
  bc_rows = []
  for era_name in DEFAULT_ERAS:
    in_era = vol_era == era_name
    if in_era.sum() < 120:
      continue
    sep_vol = separation_test(vol[in_era], fwd["fvol_30"][in_era], 2, 0, n_sims=200)
    sep_chop = separation_test(chop[in_era], tf_pnl_30[in_era], 2, 0, n_sims=200)
    bc_rows.append(
      {
        "era": era_name,
        "vol_fvol30_hi_minus_lo": round(sep_vol["observed"], 4),
        "vol_p": round(sep_vol["p_value"], 3),
        "chop_trendpnl30_trend_minus_chop": round(sep_chop["observed"], 4),
        "chop_p": round(sep_chop["p_value"], 3),
      }
    )
  table_bc = pd.DataFrame(bc_rows)
  print("\n=== B/C by era ===")
  print(table_bc.to_string(index=False))
  table_bc.to_csv(f"{OUT}/BC_by_era.csv", index=False)

  # D. risk composite
  risk = base["regime_risk"].loc[START:]
  table_d = forward_stats(risk, fwd[["fret_30", "fvol_30", "fadverse_30"]])[
    ["n", "share", "fret_30_mean", "fret_30_median", "fvol_30_mean", "fadverse_30_mean"]
  ].round(4)
  table_d.index = table_d.index.map(
    {0: "calm_uptrend", 1: "volatile_uptrend", 2: "range", 3: "slow_bleed", 4: "stress"}
  )
  print("\n=== D. BTC risk composite ===")
  print(table_d.to_string())
  for hi_state, lo_state, label in (
    (0, 3, "calm_uptrend - slow_bleed"),
    (4, 3, "stress - slow_bleed"),
    (0, 2, "calm_uptrend - range"),
  ):
    sep_ret = separation_test(risk, fwd["fret_30"], hi_state, lo_state, n_sims=400)
    sep_adverse = separation_test(risk, fwd["fadverse_30"], lo_state, hi_state, n_sims=400)
    first, second = label.split(" - ")
    print(
      f"{label}: fret30 spread {sep_ret['observed']:.4f} (p={sep_ret['p_value']:.3f}); "
      f"P(-10%/30d) {second} minus {first}: {sep_adverse['observed']:.3f} (p={sep_adverse['p_value']:.3f})"
    )
  table_d.to_csv(f"{OUT}/D_btc_risk_states.csv")

  # E. BTC regime vs own regime for alts
  cfg = RegimeConfig()
  btc_trend_all = base["regime_trend"]
  alt_rows = []
  for sym in ["eth", "xrp", "ltc", "ada", "doge"]:
    alt = load(sym)["close"]
    start = max(pd.Timestamp(START), alt.index[0] + pd.Timedelta(days=700))
    own = compute_regime(alt.to_frame(), cfg)["regime_trend"].loc[start:]
    btc_trend = btc_trend_all.reindex(own.index)
    warm = (own != WARMUP) & (btc_trend != WARMUP)
    own, btc_trend = own[warm], btc_trend[warm]
    agree = np.where((own == 1) & (btc_trend == 1), 1, np.where((own == -1) & (btc_trend == -1), -1, 0))
    both = pd.Series(agree, index=own.index)
    alt_fret30 = forward_frame(alt.loc[own.index[0] :])["fret_30"].reindex(own.index)
    record = {"alt": sym.upper(), "days": len(own), "agree_share": round((own == btc_trend).mean(), 2)}
    for source, labels in (("own", own), ("btc", btc_trend), ("both", both)):
      sep = separation_test(labels, alt_fret30, 1, -1, n_sims=300)
      gate = gate_vs_random(alt.reindex(labels.index), labels, on_states=(1,), n_sims=150)
      record[f"{source}_spread30"] = round(sep["observed"], 3)
      record[f"{source}_p"] = round(sep["p_value"], 3)
      record[f"{source}_gate_sharpe"] = round(gate["sharpe"], 2)
      record[f"{source}_gate_maxdd"] = round(gate["max_dd_log"], 2)
    # days from btc flip to the alt's flip into the same state
    lags = []
    own_flips = own[own != own.shift()].iloc[1:]
    btc_flips = btc_trend[btc_trend != btc_trend.shift()].iloc[1:]
    for flip_date, state in own_flips.items():
      if state == 0:
        continue
      candidates = btc_flips[(btc_flips == state) & (btc_flips.index <= flip_date + pd.Timedelta(days=60))]
      if len(candidates):
        nearest = candidates.index[np.argmin(np.abs((candidates.index - flip_date).days))]
        lags.append((flip_date - nearest).days)
    lags = np.array(lags)
    record["median_days_btc_leads"] = float(np.median(lags)) if len(lags) else np.nan
    record["share_btc_first"] = round(float((lags > 0).mean()), 2) if len(lags) else np.nan
    alt_rows.append(record)
  table_e = pd.DataFrame(alt_rows)
  print("\n=== E. Alt regime source: own EMA200 vs BTC EMA200 vs both-agree (30d fwd alt return spread bull-bear) ===")
  print(table_e.to_string(index=False))
  table_e.to_csv(f"{OUT}/E_alt_regime_source.csv", index=False)

  # F. hysteresis frontier
  frontier_rows = []
  for enter in (0.0, 0.25, 0.5, 1.0):
    for confirm in (1, 2, 3, 5):
      variant = RegimeConfig(trend_enter=enter, trend_exit=0.0, trend_confirm=confirm)
      trend = compute_regime(btc.to_frame(), variant)["regime_trend"].loc[START:]
      flips = flip_stats(trend, 365)
      lag30 = lag_summary(turning_point_lag(trend, btc.loc[START:], threshold=0.30))
      lag50 = lag_summary(turning_point_lag(trend, btc.loc[START:], threshold=0.50))
      frontier_rows.append(
        {
          "enter": enter,
          "confirm": confirm,
          "flips_per_year": round(flips["flips_per_year"], 2),
          "share_runs_le_5": round(flips["share_runs_le_5"], 2),
          "median_run": flips["median_run"],
          "lag50_median": lag50["median_lag"],
          "lag50_p75": lag50["p75_lag"],
          "turns50_det/needed": f"{lag50['detected']}/{lag50['needed_flip']}",
          "lag30_median": lag30["median_lag"],
          "turns30_det/needed": f"{lag30['detected']}/{lag30['needed_flip']}",
        }
      )
  table_f = pd.DataFrame(frontier_rows)
  print("\n=== F. Stability vs lag frontier (BTC daily, EMA200 z) ===")
  print(table_f.to_string(index=False))
  table_f.to_csv(f"{OUT}/F_hysteresis_frontier.csv", index=False)


if __name__ == "__main__":
  main()
