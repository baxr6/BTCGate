"""switchboard, causality and live == backtest (python -m tests.test_flow)"""

import os
import pandas as pd
import warnings

warnings.filterwarnings("ignore")
from btcgate import (
  BTCGateConfig,
  btcgate_compute_all,
  btcgate_load_vision_daily,
  btcgate_fetch_coinalyze_liquidations,
  btcgate_funding_per_8h,
  __version__,
)
from btcgate.validate import btcgate_check_causality, btcgate_check_warmup

print(f"BTCGate {__version__}")
BINANCE_DIR = "/freqtrade/user_data/data/binance/futures/"
link = btcgate_load_vision_daily("LINK")
link["funding_8h"] = btcgate_funding_per_8h(
  pd.read_feather(BINANCE_DIR + "LINK_USDT_USDT-1h-funding_rate.feather"), link.index, 24.0
)
have_key = bool(os.environ.get("COINALYZE_API_KEY"))
if have_key:
  liq = btcgate_fetch_coinalyze_liquidations(["LINK"])["LINK"]
  link = link.join(liq, how="left")
btc = btcgate_load_vision_daily("BTC")[["close"]]

# 1. switch wiring
base = btcgate_compute_all(link, BTCGateConfig())
assert (base.btcgate_direction == -9).all() and (base.btcgate_direction_n == 0).all(), (
  "direction must be off by default"
)
one = btcgate_compute_all(link, BTCGateConfig(flow_crowd=True))
assert one.btcgate_direction_n.max() == 1
full_cfg = BTCGateConfig(divergence=True, flow_liquidations=True, flow_crowd=True, flow_taker=True)
full = btcgate_compute_all(link, full_cfg, market=btc)
print(
  f"[switches] default: direction off | crowd only: max components {int(one.btcgate_direction_n.max())} | "
  f"all on: max components {int(full.btcgate_direction_n.max())} (liquidations {'on' if have_key else 'no key -> dropped'})"
)

# 2. causality + live==backtest, every module on
cols = [
  "btcgate_risk_level",
  "btcgate_direction_score",
  "btcgate_direction",
  "btcgate_turb",
  "btcgate_trend",
  "btcgate_div",
]
joint = link.join(btc.rename(columns={"close": "mclose"}), how="left")
compute_fn = lambda frame: btcgate_compute_all(
  frame.drop(columns=["mclose"]), full_cfg, market=frame[["mclose"]].rename(columns={"mclose": "close"})
)
checks = btcgate_check_causality(compute_fn, joint, cols, n_points=20, min_rows=700)
print(f"[causality] {checks.ok.mean():.1%} of {len(checks)} checks identical")
assert checks.ok.all(), checks[~checks.ok]
warmup = btcgate_check_warmup(compute_fn, joint, cols, histories=(800,), n_points=20)
print("[live==backtest @800]", {key[0]: round(rate, 6) for key, rate in warmup.mismatch_rate.items()})
