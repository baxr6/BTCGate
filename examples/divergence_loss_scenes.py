"""does divergence at entry explain a strategy's losses (python examples/divergence_loss_scenes.py <backtest_trades_zip>)"""

import sys
import zipfile
import json
import numpy as np
import pandas as pd

sys.path.insert(0, ".")
from btcgate import compute_divergence, DIV_LABELS, WARMUP
from btcgate.compat import check_causality, check_warmup, shuffle_runs

DATA_DIR = "/freqtrade/user_data/data/binance/"
btc = pd.read_feather(DATA_DIR + "BTC_USDT-1d.feather").set_index("date")[["close"]]


def coin_1d(sym):
  return pd.read_feather(f"{DATA_DIR}futures/{sym}_USDT_USDT-1d-futures.feather").set_index("date")[["close"]]


# causality / warm-up of the new axis (LINK vs BTC)
link = coin_1d("LINK")
joint = link.join(btc.rename(columns={"close": "mclose"}), how="inner")
divergence_of = lambda frame: compute_divergence(
  frame[["close"]], frame[["mclose"]].rename(columns={"mclose": "close"})
)  # noqa: E731
cols = ["regime_rel_z", "regime_rel", "regime_div"]
causal = check_causality(divergence_of, joint, cols, n_points=25, min_rows=700)
print(f"[causality] divergence axis: {causal.ok.mean():.1%} of {len(causal)} checks identical")
warmup = check_warmup(divergence_of, joint, cols, histories=(800,), n_points=30)
print("[warm-up 800 candles]", warmup.round(4).to_dict("index"))


# trades
def load(path):
  archive = zipfile.ZipFile(path)
  name = [
    member
    for member in archive.namelist()
    if member.endswith(".json") and "config" not in member and "meta" not in member
  ][0]
  return pd.DataFrame(list(json.loads(archive.read(name))["strategy"].values())[0]["trades"])


trades = pd.concat([load(path) for path in sys.argv[1:]], ignore_index=True)
trades["open_date"] = pd.to_datetime(trades.open_date, utc=True)
trades["liq"] = trades.exit_reason.str.contains("liquid")
labels = {}
for pair in trades.pair.unique():
  sym = pair.split("/")[0]
  div = compute_divergence(coin_1d(sym), btc)["regime_div"].copy()
  div.index = div.index + pd.Timedelta(days=1)  # known at the daily close
  labels[pair] = div


def attach(labels_by_pair):
  """label each trade with its pair's divergence state at the open"""
  parts = []
  for pair, pair_trades in trades.groupby("pair"):
    div = labels_by_pair[pair]
    pos = np.searchsorted(div.index.values, pair_trades.open_date.values, side="right") - 1
    values = np.where(pos >= 0, div.to_numpy()[np.clip(pos, 0, None)], WARMUP)
    parts.append(pd.Series(values, index=pair_trades.index))
  return pd.concat(parts).reindex(trades.index)


trades["div"] = attach(labels)
labelled = trades[trades["div"] != WARMUP]
n_warm = int((trades["div"] == WARMUP).sum())
print(f"\ntrades {len(trades)}, labelled {len(labelled)} (warm-up excluded: {n_warm})")
by_state = labelled.groupby("div").agg(
  trades=("profit_abs", "size"),
  net=("profit_abs", "sum"),
  per_trade=("profit_abs", "mean"),
  liq=("liq", "sum"),
  liq_days=("open_date", lambda dates: dates[labelled.loc[dates.index, "liq"]].dt.date.nunique()),
  win_pct=("profit_abs", lambda profits: (profits > 0).mean() * 100),
)
by_state["liq_pct"] = by_state.liq / by_state.trades * 100
by_state.index = [DIV_LABELS[div_state] for div_state in by_state.index]
print(by_state.round(2).to_string())

# random baseline, shuffle each pair's label runs
rng = np.random.default_rng(0)
random_liq = {state: [] for state in DIV_LABELS}
random_spread = []
for _ in range(200):
  fake = {}
  for pair, div in labels.items():
    valid = div != WARMUP
    shuffled = div.copy()
    shuffled[valid] = shuffle_runs(div[valid], rng).to_numpy()
    fake[pair] = shuffled
  fake_div = attach(fake)
  usable = fake_div != WARMUP
  for state in DIV_LABELS:
    in_state = usable & (fake_div == state)
    random_liq[state].append(trades.liq[in_state].mean() * 100 if in_state.any() else np.nan)
  stronger = trades.profit_abs[usable & (fake_div == 1)].mean()
  weaker = trades.profit_abs[usable & (fake_div == -1)].mean()
  random_spread.append(stronger - weaker)
print("\nliquidation rate per state vs 200 duration-matched random labellings:")
for state, name in DIV_LABELS.items():
  if name not in by_state.index:
    continue
  observed = by_state.loc[name, "liq_pct"]
  rates = np.array(random_liq[state])
  rates = rates[~np.isnan(rates)]
  p_value = (np.sum(rates >= observed) + 1) / (len(rates) + 1)
  print(
    f"  {name:<20} observed {observed:5.2f}%  random mean {rates.mean():5.2f}%  p(random >= observed) {p_value:.3f}"
  )
observed_spread = labelled.profit_abs[labelled["div"] == 1].mean() - labelled.profit_abs[labelled["div"] == -1].mean()
random_spread = np.array(random_spread)
p_value = (np.sum(random_spread >= observed_spread) + 1) / (len(random_spread) + 1)
print(
  f"\nP&L spread coin_stronger - coin_weaker: observed {observed_spread:+.2f}/trade, "
  f"random mean {random_spread.mean():+.2f}, random 95th {np.quantile(random_spread, 0.95):+.2f}, p = {p_value:.3f}"
)
labelled = labelled.assign(year=labelled.open_date.dt.year, name=labelled["div"].map(DIV_LABELS))
print("\nper-trade P&L by year x state:")
print(pd.pivot_table(labelled, index="year", columns="name", values="profit_abs", aggfunc="mean").round(2).to_string())
by_pair = labelled[labelled["div"].isin([-1, 1])].groupby(["pair", "div"]).profit_abs.mean().unstack()
print(
  f"\npairs where coin_stronger beats coin_weaker: "
  f"{int((by_pair[1] > by_pair[-1]).sum())}/{int(by_pair.notna().all(axis=1).sum())}"
)
trades.assign(div_name=trades["div"].map(lambda div_state: DIV_LABELS.get(div_state, "warmup"))).drop(
  columns=["orders"], errors="ignore"
).to_csv("results/divergence_labelled_trades.csv", index=False)
