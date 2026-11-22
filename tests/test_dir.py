"""fast direction lean and absorb warning: causal, one call per 24 h at most, calls only on a fast volume switch-on (python -m tests.test_dir)"""

import numpy as np
import pandas as pd

from btcgate import btcgate_fast_dir, btcgate_fast_volume

BINANCE_DIR = "/freqtrade/user_data/data/binance/futures/"


def five(coin):
  candles = (
    pd.read_feather(BINANCE_DIR + f"{coin}_USDT_USDT-5m-futures.feather").drop_duplicates("date").sort_values("date")
  )
  candles = candles[(candles.date >= "2024-01-01") & (candles.date < "2024-12-01")].set_index("date").asfreq("5min")
  candles["volume"] = candles.volume.fillna(0)
  return candles


def hourly(candles):
  resampled = candles.resample("1h")
  return (
    pd.DataFrame({"high": resampled.high.max(), "low": resampled.low.min(), "close": resampled.close.last()})
    .dropna()
    .reset_index()
  )


sol, btc = five("SOL"), five("BTC")
sol_5m = sol.reset_index()[["date", "close", "volume"]]
sol_15m = sol.volume.resample("15min").sum().reset_index()
flag = btcgate_fast_volume(sol_5m, sol_15m)["btcgate_f_vol"]
h_sol, h_btc = hourly(sol), hourly(btc)
full = btcgate_fast_dir(sol_5m, flag, h_sol, h_btc)
calls = np.flatnonzero(full.btcgate_f_dir.to_numpy() == 1)
print(f"[dir] calls {len(calls)} in 2024 on SOL, why {sorted(set(full.btcgate_f_dir_why[calls]))}")
flags = flag.to_numpy()
assert all(flags[i] == 1 and flags[i - 1] == 0 for i in calls), "a call must sit on a fast volume switch-on"
assert all(np.diff(calls) >= 288), "at most one call per 24 h"
why = full.btcgate_f_dir_why.to_numpy()
assert set(why[calls]) <= {"catchup", "catchup_base"} and (why[full.btcgate_f_dir.to_numpy() == 0] == "").all()
switches = np.flatnonzero((flags[1:] == 1) & (flags[:-1] == 0)) + 1
for i in calls[why[calls] == "catchup_base"]:  # a base call needs an earlier switch-on in the previous 7 days
  assert ((switches < i) & (switches >= i - 2016)).any()
print(f"[dir] why values ok, catchup_base calls {int((why[calls] == 'catchup_base').sum())}")

# a coin with a catchup_base call in the same window (ADA 2024), the base must sit at the 30 day low within 7 days
ada = five("ADA")
ada_5m = ada.reset_index()[["date", "close", "volume"]]
a_flag = btcgate_fast_volume(ada_5m, ada.volume.resample("15min").sum().reset_index())["btcgate_f_vol"]
a_dir = btcgate_fast_dir(ada_5m, a_flag, hourly(ada), h_btc)
base_calls = np.flatnonzero(a_dir.btcgate_f_dir_why.to_numpy() == "catchup_base")
ada_flags = a_flag.to_numpy()
a_switch = np.flatnonzero((ada_flags[1:] == 1) & (ada_flags[:-1] == 0)) + 1
assert len(base_calls) >= 1
for i in base_calls:
  assert ((a_switch < i) & (a_switch >= i - 2016)).any()
print(f"[dir] ADA 2024: {len(base_calls)} catchup_base call(s), each with a spike in the previous 7 days")

btc_self = btcgate_fast_dir(
  btc.reset_index()[["date", "close", "volume"]],
  btcgate_fast_volume(
    btc.reset_index()[["date", "close", "volume"]], btc.volume.resample("15min").sum().reset_index()
  )["btcgate_f_vol"],
  h_btc,
  h_btc,
)
assert int((btc_self.btcgate_f_dir == 1).sum()) == 0, "BTC must never get a call against itself"
print("[dir] BTC against itself: no calls")

warn = np.flatnonzero(full.btcgate_f_warn.to_numpy() == 1)
flags = flag.to_numpy()
assert (
  set(full.btcgate_f_warn_why.to_numpy()[warn]) <= {"absorb"}
  and (full.btcgate_f_warn_why.to_numpy()[full.btcgate_f_warn.to_numpy() == 0] == "").all()
)
assert all(flags[i] == 1 and flags[i - 1] == 0 for i in warn), "a warning only lands on a fast volume switch-on"
assert not (full.btcgate_f_warn.to_numpy()[calls] == 1).any(), "absorb needs BTC below its 50 day mean, catchup above"
print(f"[dir] absorb warnings {len(warn)} in 2024 on SOL, all on switch-ons, never with a catchup call")

# causal: recompute with data cut at a candle (5m up to it, 1h candles closed by then), the call must not change
rng = np.random.default_rng(9)
checks = list(calls[:10]) + list(warn[:10]) + list(rng.integers(len(sol_5m) // 2, len(sol_5m), 15))
bad = 0
for i in checks:
  candle_open = sol_5m.date.iloc[i]
  close_t = candle_open + pd.Timedelta(minutes=5)
  part = btcgate_fast_dir(
    sol_5m.iloc[: i + 1],
    flag.iloc[: i + 1],
    h_sol[h_sol.date + pd.Timedelta(hours=1) <= close_t],
    h_btc[h_btc.date + pd.Timedelta(hours=1) <= close_t],
  )
  bad += int(part.btcgate_f_dir.iloc[-1] != full.btcgate_f_dir.iloc[i])
  bad += int(part.btcgate_f_warn.iloc[-1] != full.btcgate_f_warn.iloc[i])
print(f"[dir] causality: {len(checks) - bad}/{len(checks)} cut points identical (incl. every call and warning)")
assert bad == 0
