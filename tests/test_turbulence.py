"""turbulence causality, live == backtest and the validation numbers (python -m tests.test_turbulence)"""

import glob
import numpy as np
import pandas as pd
import warnings

warnings.filterwarnings("ignore")
from btcgate import btcgate_compute_turbulence, btcgate_funding_per_8h, __version__
from btcgate.validate import btcgate_check_causality, btcgate_check_warmup

BINANCE_DIR = "/freqtrade/user_data/data/binance/futures/"
BYBIT_DIR = "/freqtrade/user_data/data/bybit/futures/"


def rd(path):
  try:
    return pd.read_feather(path)
  except Exception:
    return None


def frame(candles, fund):
  merged = candles.copy()
  merged["funding_8h"] = btcgate_funding_per_8h(fund, merged.index, 24.0)
  return merged


def targets(candles):
  fmax = candles.high[::-1].rolling(7, min_periods=7).max()[::-1].shift(-1)
  fmin = candles.low[::-1].rolling(7, min_periods=7).min()[::-1].shift(-1)
  return (fmax >= candles.close * 1.15).astype(float).where(fmax.notna()), (fmin <= candles.close * 0.85).astype(
    float
  ).where(fmin.notna())


print(f"BTCGate {__version__}")
# 1. causality + warm-up on LINK (binance 1d + funding)
link = frame(
  rd(BINANCE_DIR + "LINK_USDT_USDT-1d-futures.feather").set_index("date"),
  rd(BINANCE_DIR + "LINK_USDT_USDT-1h-funding_rate.feather"),
)
turb_fn = lambda candles: btcgate_compute_turbulence(candles)
cols = ["btcgate_vol_z", "btcgate_fund_z", "btcgate_turb"]
checks = btcgate_check_causality(turb_fn, link, cols, n_points=25, min_rows=300)
print(f"[causality] {checks.ok.mean():.1%} of {len(checks)} checks identical")
assert checks.ok.all()
warmup = btcgate_check_warmup(turb_fn, link, cols, histories=(800,), n_points=30)
print("[live==backtest @800 bars]", warmup.round(6).to_dict("index"))
assert (warmup.mismatch_rate == 0).all()

# 2. reproduce the validation on majors / binance held-out / bybit new
sets = {"majors": [], "binance new": [], "bybit new": []}
for path in sorted(glob.glob(BINANCE_DIR + "*-1d-futures.feather")):
  coin = path.split("/")[-1].split("_")[0]
  daily, funding = rd(path), rd(f"{BINANCE_DIR}{coin}_USDT_USDT-1h-funding_rate.feather")
  if daily is None or funding is None or len(daily) < 500:
    continue
  sets["majors"].append((coin, frame(daily.set_index("date")[["open", "high", "low", "close", "volume"]], funding)))
for coin in "1000BONK 1000FLOKI 1000PEPE 1000RATS 1000SATS AEVO BB BOME ENA ENS ETHFI FET JTO LDO NOT ONDO ORDI PENDLE POLYX PYTH REZ STX TIA TNSR TURBO W WIF WLD".split():
  hourly, funding = (
    rd(f"{BINANCE_DIR}{coin}_USDT_USDT-1h-futures.feather"),
    rd(f"{BINANCE_DIR}{coin}_USDT_USDT-1h-funding_rate.feather"),
  )
  if hourly is None or funding is None:
    continue
  day_frame = (
    hourly.set_index("date")
    .resample("1D")
    .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    .dropna()
  )
  sets["binance new"].append((coin, frame(day_frame, funding)))
for coin in (
  "AERO CAKE EIGEN HBAR ICP JUP MNT MORPHO PAXG POL POPCAT RENDER SEI STRK TAO ONG COTI FARTCOIN BERA KAITO".split()
):
  daily, funding = (
    rd(f"{BYBIT_DIR}{coin}_USDT_USDT-1d-futures.feather"),
    rd(f"{BYBIT_DIR}{coin}_USDT_USDT-1h-funding_rate.feather"),
  )
  if daily is None or funding is None:
    continue
  sets["bybit new"].append((coin, frame(daily.set_index("date")[["open", "high", "low", "close", "volume"]], funding)))
rows = []
for name, items in sets.items():
  parts = []
  for coin, day_frame in items:
    turb = btcgate_compute_turbulence(day_frame)
    turb["up15"], turb["dn15"] = targets(day_frame)
    turb["sym"] = coin
    parts.append(turb[(turb.btcgate_turb != -9) & turb.up15.notna()])
  pooled = pd.concat(parts)
  if name == "majors":
    pooled = pooled[pooled.index >= "2020-06-01"]
  for lvl, lab in ((2, "HIGH"), (1, "ELEVATED")):
    mask = pooled.btcgate_turb == lvl
    per = (
      pooled.assign(m=mask)
      .groupby("sym")
      .apply(
        lambda group: (
          group.loc[group.m, "up15"].mean() / group.up15.mean()
          if group.m.sum() >= 5 and group.up15.mean() > 0
          else np.nan
        )
      )
    )
    rows.append(
      {
        "set": name,
        "coins": pooled.sym.nunique(),
        "level": lab,
        "days%": round(mask.mean() * 100, 1),
        "up15 lift": round(pooled.loc[mask, "up15"].mean() / pooled.up15.mean(), 2),
        "dn15 lift": round(pooled.loc[mask, "dn15"].mean() / pooled.dn15.mean(), 2),
        "coins agree": f"{int((per > 1).sum())}/{int(per.notna().sum())}",
      }
    )
print(pd.DataFrame(rows).to_string(index=False))

# 3. rolling 24h, causality + live == backtest on LINK 1h
from btcgate import btcgate_compute_turbulence_rolling

link_1h = rd(BINANCE_DIR + "LINK_USDT_USDT-1h-futures.feather").set_index("date")[["close", "volume"]].iloc[-6000:]
link_funding = rd(BINANCE_DIR + "LINK_USDT_USDT-1h-funding_rate.feather")
rfn = lambda candles: btcgate_compute_turbulence_rolling(candles, link_funding[link_funding.date <= candles.index[-1]])
rcols = ["btcgate_r_vol_z", "btcgate_r_fund_z", "btcgate_r_turb"]
rolling_checks = btcgate_check_causality(rfn, link_1h, rcols, n_points=15, min_rows=2000)
print(f"[rolling causality] {rolling_checks.ok.mean():.1%} of {len(rolling_checks)} checks identical")
assert rolling_checks.ok.all()
rolling_warmup = btcgate_check_warmup(rfn, link_1h, rcols, histories=(1600,), n_points=15)
print("[rolling live==backtest @1600 1h bars]", rolling_warmup.round(6).to_dict("index"))
assert (rolling_warmup.mismatch_rate == 0).all()
