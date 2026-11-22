"""the engine runs without freqtrade, and its informative merge is freqtrade's (python -m tests.test_engine)"""

import subprocess
import sys

import numpy as np
import pandas as pd

from btcgate.engine import BTCGateEngine, btcgate_merge_informative

# importing the engine must not pull freqtrade in: other runners don't have it
out = subprocess.run([sys.executable, "-c", "import sys, btcgate.engine; print('freqtrade' in sys.modules)"],
                     capture_output=True, text=True, check=True).stdout.strip()
print(f"[engine] imports without freqtrade: {out == 'False'}")
assert out == "False"
assert BTCGateEngine.TIMEFRAME == "5m" and BTCGateEngine.STARTUP == 2450

# 1h and 1d candles onto 5m, with gaps and a frame that starts mid-candle, cell for cell against freqtrade's own merge
from freqtrade.strategy import merge_informative_pair  # noqa: E402

rng = np.random.default_rng(1)
n_cases = 0
for timeframe, freq, rows in (("1h", "1h", 300), ("1d", "1D", 60)):
  for trial in range(20):
    start = pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(minutes=5 * int(rng.integers(0, 2000)))
    df = pd.DataFrame({"date": pd.date_range(start, periods=1500, freq="5min"), "close": rng.random(1500)})
    inf = pd.DataFrame({"date": pd.date_range("2025-12-25", periods=rows, freq=freq, tz="UTC"), "x": rng.random(rows)})
    inf = inf.drop(inf.sample(frac=0.1, random_state=trial).index).reset_index(drop=True)
    pd.testing.assert_frame_equal(merge_informative_pair(df, inf, "5m", timeframe, ffill=True),
                                  btcgate_merge_informative(df, inf, "5m", timeframe), check_exact=True)
    n_cases += 1
print(f"[engine] informative merge identical to freqtrade's: {n_cases}/{n_cases} random cases (1h and 1d, gaps, late starts)")
