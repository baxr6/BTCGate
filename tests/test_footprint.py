"""footprint layers: contested spike and forced move, rules and causality on synthetic data (python -m tests.test_footprint)"""

import numpy as np
import pandas as pd

from btcgate import btcgate_contested, btcgate_forced

rng = np.random.default_rng(3)
n_bars = 288 * 40
dates = pd.date_range("2026-01-01", periods=n_bars, freq="5min", tz="UTC")
close = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, n_bars)))
open_ = np.r_[close[0], close[:-1]]
candles_5m = pd.DataFrame(
  {"date": dates, "open": open_, "high": np.maximum(open_, close), "low": np.minimum(open_, close), "close": close}
)
vol = rng.uniform(900, 1100, n_bars)
buy = vol * rng.uniform(0.45, 0.55, n_bars)
oi_values = 1e6 * np.exp(np.cumsum(rng.normal(0, 0.0005, n_bars)))
planted = n_bars - 200  # plant a forced dump on candles j-2..j: big drop, sellers aggressive, open interest draining
close[planted - 2 : planted + 1] = close[planted - 3] * np.exp(np.array([-0.01, -0.02, -0.03]))
candles_5m.loc[planted - 2 : planted, "close"] = close[planted - 2 : planted + 1]
candles_5m.loc[planted - 2 : planted, "open"] = np.r_[close[planted - 3], close[planted - 2 : planted]]
buy[planted - 2 : planted + 1] = vol[planted - 2 : planted + 1] * 0.2
oi_values[planted - 1 :] *= 0.95
taker = pd.DataFrame({"date": dates, "volume": vol, "taker_buy": buy})
ois = pd.DataFrame({"date": dates + pd.Timedelta(minutes=5), "open_interest": oi_values})
candles_15m = (
  candles_5m.set_index("date")
  .resample("15min")
  .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
  .reset_index()
)

forced = btcgate_forced(candles_5m, candles_15m, taker, ois)
hits = np.flatnonzero(forced.btcgate_forced.to_numpy() != 0)
first = hits[(hits >= planted - 2) & (hits <= planted)]
assert len(first) == 1 and forced.btcgate_forced.iloc[first[0]] == -1, hits[-5:]  # fires once the window qualifies
assert np.all(np.diff(hits) >= 12), "at most one per 60 minutes"
print(f"[footprint] forced dump found at the planted candle, {len(hits)} forced events, refractory ok")

# causality: cutting the data at a candle must not change that candle's value
for i in [first[0], planted, planted - 50, n_bars - 1000]:
  part = btcgate_forced(
    candles_5m.iloc[: i + 1],
    candles_15m[candles_15m.date + pd.Timedelta(minutes=15) <= candles_5m.date.iloc[i] + pd.Timedelta(minutes=5)],
    taker[taker.date <= candles_5m.date.iloc[i]],
    ois[ois.date <= candles_5m.date.iloc[i] + pd.Timedelta(minutes=5)],
  )
  assert part.btcgate_forced.iloc[-1] == forced.btcgate_forced.iloc[i]
  assert np.isclose(part.btcgate_forced_z.iloc[-1], forced.btcgate_forced_z.iloc[i], equal_nan=True)
print("[footprint] forced: cut points identical (no lookahead)")

flag = pd.Series(np.zeros(n_bars))
flag[[1000, 1001, 1100, 5000]] = 1  # switch-ons at 1000, 1100 (within 24 h of 1000), 5000
buy2 = buy.copy()
buy2[998:1001] = vol[998:1001] * 0.5  # balanced at 1000
buy2[4998:5001] = vol[4998:5001] * 0.9  # one-sided at 5000
contested = btcgate_contested(candles_5m, flag, pd.DataFrame({"date": dates, "volume": vol, "taker_buy": buy2}))
assert contested.btcgate_fp_contested.iloc[1000] == 1 and contested.btcgate_fp_contested.sum() == 1, np.flatnonzero(
  contested.btcgate_fp_contested
)
print("[footprint] contested: first switch-on in 24 h with balanced flow only")
