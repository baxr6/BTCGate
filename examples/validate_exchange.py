"""validate on exchange ohlcv, 15 majors 1d / 1h, both directions"""

import sys
import warnings
import numpy as np
import pandas as pd

sys.path.insert(0, ".")
warnings.filterwarnings("ignore")
from btcgate import RegimeConfig, compute_regime, scale_bars
from btcgate.compat import forward_frame, separation_test, gate_vs_random, gate_backtest, flip_stats

DATA_DIR = "/freqtrade/user_data/data/binance/"
PAIRS = "ETH BCH XRP LTC TRX ETC LINK XLM ADA XMR DASH ZEC XTZ ATOM".split()
N_SIMS = 200
btc = pd.read_feather(DATA_DIR + "BTC_USDT-1d.feather").set_index("date")
btc_trend = compute_regime(btc[["open", "high", "low", "close"]], RegimeConfig())["regime_trend"]
rows = []
for sym in ["BTC"] + PAIRS:
  candles = pd.read_feather(f"{DATA_DIR}futures/{sym}_USDT_USDT-1d-futures.feather").set_index("date")[
    ["open", "high", "low", "close"]
  ]
  own_trend = compute_regime(candles, RegimeConfig())["regime_trend"]
  forward = forward_frame(candles["close"], horizons=(7, 30))
  for regime_from, trend in (("own", own_trend), ("BTC", btc_trend.reindex(candles.index).fillna(-9).astype(int))):
    if sym == "BTC" and regime_from == "BTC":
      continue
    trend = trend[trend != -9]
    close = candles["close"].reindex(trend.index)
    fwd = forward.reindex(trend.index)
    record = {
      "coin": sym,
      "regime_from": regime_from,
      "days": len(trend),
      "flips_yr": round(flip_stats(trend, 365).get("flips_per_year", np.nan), 1),
    }
    for horizon in (7, 30):
      sep = separation_test(trend, fwd[f"fret_{horizon}"], 1, -1, n_sims=N_SIMS, seed=1)
      record[f"spread{horizon}"], record[f"p{horizon}"] = round(sep["observed"], 4), round(sep["p_value"], 3)
    for gate, long_states, short_states in (("long", (1,), ()), ("short", (), (-1,)), ("longshort", (1,), (-1,))):
      result = gate_vs_random(close, trend, long_states, n_sims=N_SIMS, seed=2, short_states=short_states)
      record[f"{gate}_sharpe"] = round(result["sharpe"], 2)
      record[f"{gate}_pct"] = round(result["sharpe_pctile_vs_random"], 2)
      record[f"{gate}_dd"] = round(result["max_dd_log"], 2)
    hold = gate_backtest(close, pd.Series(1, index=trend.index))
    record["hold_sharpe"] = round(hold["sharpe"], 2)
    rows.append(record)
  print(f"  done {sym}", flush=True)
results_1d = pd.DataFrame(rows)
results_1d.to_csv("results/exchange_1d_validation.csv", index=False)
pd.set_option("display.width", 250)
print("\n=== 1d trend regime, binance futures, since each coin's warm-up ===")
print(
  results_1d[
    [
      "coin",
      "regime_from",
      "days",
      "flips_yr",
      "spread30",
      "p30",
      "long_sharpe",
      "long_pct",
      "short_sharpe",
      "short_pct",
      "longshort_sharpe",
      "longshort_pct",
      "hold_sharpe",
    ]
  ].to_string(index=False)
)
for regime_from in ("own", "BTC"):
  alts = results_1d[(results_1d.regime_from == regime_from) & (results_1d.coin != "BTC")]
  print(
    f"\n{regime_from}-regime over {len(alts)} alts: spread30 > random-95% in {(alts.p30 < 0.05).sum()}; long gate beats 95% of random in {(alts.long_pct > 0.95).sum()}, "
    f"short gate in {(alts.short_pct > 0.95).sum()}, long-short in {(alts.longshort_pct > 0.95).sum()}; median short sharpe {alts.short_sharpe.median():+.2f}, "
    f"median long sharpe {alts.long_sharpe.median():+.2f} vs hold {alts.hold_sharpe.median():+.2f}"
  )

# intraday: the package's 1h per-pair config
cfg1h = RegimeConfig(
  timeframe="1h",
  trend_len=scale_bars(5, "1h"),
  trend_sigma_len=scale_bars(4, "1h"),
  chop_len=scale_bars(1, "1h"),
  vol_len=scale_bars(1, "1h"),
  vol_rank_len=scale_bars(14, "1h"),
  dd_len=scale_bars(14, "1h"),
)
rows = []
for sym in ["BTC"] + PAIRS:
  candles = pd.read_feather(f"{DATA_DIR}futures/{sym}_USDT_USDT-1h-futures.feather").set_index("date")[
    ["open", "high", "low", "close"]
  ]
  candles = candles[candles.index >= "2021-01-01"]
  regime = compute_regime(candles, cfg1h)
  forward = forward_frame(candles["close"], horizons=(24,))
  trend, vol = regime["regime_trend"], regime["regime_vol"]
  trend_sep = separation_test(trend, forward["fret_24"], 1, -1, n_sims=100, seed=3)
  vol_sep = separation_test(vol, forward["fvol_24"], 2, 0, n_sims=100, seed=4)
  rows.append(
    {
      "coin": sym,
      "trend_fret24_spread": round(trend_sep["observed"], 5),
      "trend_p": round(trend_sep["p_value"], 3),
      "vol_fvol24_hi_minus_lo": round(vol_sep["observed"], 5),
      "vol_p": round(vol_sep["p_value"], 3),
      "trend_flips_per_day": round(flip_stats(trend[trend != -9], 24 * 365).get("flips_per_year", np.nan) / 365, 2),
    }
  )
  print(f"  1h done {sym}", flush=True)
results_1h = pd.DataFrame(rows)
results_1h.to_csv("results/exchange_1h_validation.csv", index=False)
print("\n=== 1h per-pair config (5-day EMA trend, 1-day vol, 14-day rank), 2021+ ===")
print(results_1h.to_string(index=False))
print(
  f"\n1h: trend separates next-24h return (p<.05) in {(results_1h.trend_p < 0.05).sum()}/15 (negative spread in {(results_1h.trend_fret24_spread < 0).sum()}); "
  f"vol separates next-24h vol in {(results_1h.vol_p < 0.05).sum()}/15"
)
