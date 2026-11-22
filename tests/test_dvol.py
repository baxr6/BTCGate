"""dvol 6h jump: closed hours only, stale feed gives no value (python -m tests.test_dvol)"""

import numpy as np
import pandas as pd

from btcgate import btcgate_dvol_flag

hours = pd.date_range("2026-03-01", periods=48, freq="1h", tz="UTC")
close = np.full(48, 50.0)
close[20] = 53.0  # +6 % vs 6 hours earlier, in the hour 20:00-21:00
dvol = pd.DataFrame({"ts": hours.as_unit("ms").asi8, "close": close})

stamps = lambda *values: pd.Series(pd.to_datetime(list(values), utc=True))  # noqa: E731
flags = btcgate_dvol_flag(stamps("2026-03-01 20:50", "2026-03-01 20:55", "2026-03-01 21:50", "2026-03-01 21:55"), dvol)
assert flags.btcgate_dvol_jump.tolist() == [0, 1, 1, 0], flags.btcgate_dvol_jump.tolist()
assert abs(flags.btcgate_dvol_6h.iloc[1] - 0.06) < 1e-9
print("[dvol] the jump shows from the candle closing with its hour, not before")

stale = btcgate_dvol_flag(stamps("2026-03-03 06:00"), dvol)  # feed stopped 30 hours earlier
assert np.isnan(stale.btcgate_dvol_6h.iloc[0]) and stale.btcgate_dvol_jump.iloc[0] == 0
print("[dvol] a stale feed gives no value")
