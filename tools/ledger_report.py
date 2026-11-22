"""scores the live ledger against the 4 pre-registered rules (python -m tools.ledger_report [db] [binance db])"""

import os
import shutil
import sys
import tempfile
import warnings
import numpy as np
import pandas as pd
from btcgate.db import btcgate_db  # noqa: E402

warnings.filterwarnings("ignore")

DB = "user_data/btcgate_monitor.sqlite"  # run from the freqtrade folder, or pass the path
BN_DB = "user_data/btcgate_binance.sqlite"
OUT = os.path.join(os.path.dirname(__file__), "..", "results", "ledger_report.csv")
MIN_N = 100
MIN_DAYS = 20  # market days with both groups present, a day is one market so days are the independent unit
# when each tag gets a real read (live since 2026-09-27; direction tags since 2026-09-28)
REVIEW = {
  "core64": "reviewed 2026-11-06",
  "breakdown": "reviewed 2026-11-06",
  "random": "reviewed 2026-11-06",
  "fdir_catchup": "2026-12-28 or 30 crypto calls from v2.40 (2026-10-19)",
  "fdir_catchup_base": "2027-03-28 or 30 calls",
  "fwarn_absorb": "reviewed 2026-11-06: failed",
  "ann_short_delist": "30 calls (about 2-3 a month)",
  "ann_short_tag": "30 calls",
  "ann_short_okx_delist": "20 calls (backtest n 19: +4.2 %, lab multiex_delist)",
}
R5_START = pd.Timestamp("2026-11-17", tz="UTC")  # pre-registered 2026-11-16, before any of its data
R5_REVIEW = "2027-04-16 or 150 market days"
R5_BACKTEST = 0.055  # R per day, 2024-26 history (81 coins, t 2.69 / 1.86), 2021-23 was +0.010 (t 0.66)
RULES = {
  "R1 coin turb HIGH": lambda trades: trades.c_turb == 2,
  "R2 BTC HIGH & against BTC trend": lambda trades: (trades.btc_turb == 2) & (trades.side * trades.btc_trend == -1),
  "R3 against coin trend": lambda trades: trades.side * trades.c_trend == -1,
  "R4 direction disagrees": lambda trades: trades.side * trades.c_direction == -1,
}


def load(path: str) -> pd.DataFrame:
  """copy the live db to a temp dir and read it there, never touches the bot's file"""
  tmp = tempfile.mkdtemp()
  for ext in ("", "-wal", "-shm"):
    if os.path.exists(path + ext):
      shutil.copy2(path + ext, os.path.join(tmp, "db.sqlite" + ext))
  with btcgate_db(f"file:{os.path.join(tmp, 'db.sqlite')}?mode=ro", uri=True) as conn:
    trades = pd.read_sql("select * from signals", conn, parse_dates=["date"])
    roll = pd.read_sql("select date, pair, close from rolling", conn, parse_dates=["date"])
  shutil.rmtree(tmp, ignore_errors=True)
  return trades, roll


def btc_adjusted(trades: pd.DataFrame, roll: pd.DataFrame) -> pd.Series:
  """24h return in the trade's direction minus btc's, from the monitor's hourly closes (market drift mostly out)"""
  closes = roll.pivot_table(index="date", columns="pair", values="close")
  btc = next((pair for pair in closes.columns if pair.startswith("BTC/")), None)
  out = []
  for trade in trades.itertuples():
    start = (trade.date + pd.Timedelta(minutes=5)).floor("1h") - pd.Timedelta(hours=1)  # last closed hour at entry
    end = start + pd.Timedelta(hours=24)
    try:
      coin_return = np.log(closes.at[end, trade.pair] / closes.at[start, trade.pair])
      btc_return = np.log(closes.at[end, btc] / closes.at[start, btc])
      out.append(trade.side * (coin_return - btc_return))
    except (KeyError, TypeError):
      out.append(np.nan)
  return pd.Series(out, index=trades.index)


def vs_random(trades: pd.DataFrame, col: str) -> pd.DataFrame:
  """per market day: each tag minus random trades on the SAME side, same day (core64 is long-only, random is 50/50)"""
  trades = trades.dropna(subset=[col]).assign(day=lambda frame: frame.date.dt.strftime("%Y-%m-%d"))
  rnd = trades[trades.tag == "random"].groupby(["day", "side"])[col].mean().rename("rnd")
  trades = trades[trades.tag != "random"].join(rnd, on=["day", "side"]).dropna(subset=["rnd"])
  rows = []
  for tag, group in trades.groupby("tag"):
    day_diff = (group[col] - group.rnd).groupby(group.day).mean()
    std_err = day_diff.std(ddof=1) / np.sqrt(len(day_diff)) if len(day_diff) > 1 else np.nan
    rows.append(
      {
        "tag": tag,
        "sides": "/".join(sorted({"long" if side > 0 else "short" for side in group.side})),
        "days": len(day_diff),
        "mean vs random %/day": day_diff.mean() * 100,
        "t": day_diff.mean() / std_err if std_err else np.nan,
        "days beat random %": (day_diff > 0).mean() * 100,
      }
    )
  return pd.DataFrame(rows)


def stats(returns: pd.Series) -> dict:
  return {
    "n": len(returns),
    "mean%": returns.mean() * 100 if len(returns) else np.nan,
    "worst5%": returns.quantile(0.05) * 100 if len(returns) >= 20 else np.nan,
  }


def day_edge(group: pd.DataFrame, mask: pd.Series, col: str, freq: str = "1D") -> tuple[int, float, float]:
  """per market day (or week): kept mean - removed mean, on periods with both. returns periods, mean edge, share > 0 %"""
  period = group.date.dt.floor(freq) if freq == "1D" else group.date.dt.tz_localize(None).dt.to_period(freq)
  kept = group[col][~mask].groupby(period[~mask]).mean()
  removed = group[col][mask].groupby(period[mask]).mean()
  both = kept.index.intersection(removed.index)
  if not len(both):
    return 0, np.nan, np.nan
  diff = kept[both] - removed[both]
  return len(both), diff.mean(), (diff > 0).mean() * 100


def rule_edge(group: pd.DataFrame, mask: pd.Series, col: str) -> float:
  kept, removed = group[col][~mask], group[col][mask]
  return kept.mean() - removed.mean() if len(kept) and len(removed) else np.nan


def nw_t(values: pd.Series, lags: int = 1) -> float:
  """mean / Newey-West standard error (24 h trades overlap the next day)"""
  values = values.dropna().to_numpy(float)
  if len(values) < 10:
    return np.nan
  err = values - values.mean()
  var = err @ err / len(values)
  for lag in range(1, lags + 1):
    var += 2 * (1 - lag / (lags + 1)) * (err[lag:] @ err[:-lag]) / len(values)
  return values.mean() / np.sqrt(var / len(values))


def r5_report(done: pd.DataFrame) -> None:
  """R5: every tag pooled, trade against the coin's direction state vs the rest, barrier units, from R5_START"""
  trades = done[(done.date >= R5_START) & done.c_direction.isin([-1, 0, 1])]
  print(f"\n=== R5 against coin direction (pre-registered 2026-11-16): all tags pooled, R units, from {R5_START.date()}")
  if trades.empty:
    print("  no scored trades yet")
    return
  removed = trades.side * trades.c_direction == -1
  day = trades.date.dt.floor("1D")
  by_day = trades.r[~removed].groupby(day[~removed]).mean() - trades.r[removed].groupby(day[removed]).mean()
  by_day = by_day.dropna()
  half = len(by_day) // 2
  print(
    f"  trades {len(trades)} (against {int(removed.sum())}), market days {len(by_day)},"
    f" day edge {by_day.mean():+.3f} R (backtest 2024-26 {R5_BACKTEST:+.3f}), NW t {nw_t(by_day):.2f},"
    f" halves {by_day.iloc[:half].mean():+.3f} / {by_day.iloc[half:].mean():+.3f}, days > 0 {(by_day > 0).mean() * 100:.0f} %"
  )
  print(f"  PASS at review ({R5_REVIEW}): day edge > 0, NW t >= 2, both halves > 0. Read only from the review date")


def score(trades: pd.DataFrame, col: str = "ret") -> pd.DataFrame:
  """rules scored in one unit: ret (% of price) or r (barrier units, ret / (2 atr), so volatility alone can't pass).
  random's edge is taken on random trades of the SAME side as the tag (core64 is long-only, random is 50/50)"""
  scale = 100 if col == "ret" else 1
  mid = trades.date.min() + (trades.date.max() - trades.date.min()) / 2
  rnd = trades[trades.tag == "random"]
  rows = []
  for rule, rule_filter in RULES.items():
    for tag, group in trades.groupby("tag"):
      mask = rule_filter(group).fillna(False).astype(bool)
      kept, removed = stats(group[col][~mask]), stats(group[col][mask])
      days, dedge, dpos = day_edge(group, mask, col)
      weeks, _, wpos = day_edge(group, mask, col, "W")
      halves = [rule_edge(group[half], mask[half], col) for half in (group.date < mid, group.date >= mid)]
      same_side = rnd[rnd.side.isin(group.side.unique())]
      rnd_edge = rule_edge(same_side, rule_filter(same_side).fillna(False).astype(bool), col)
      rows.append(
        {
          "rule": rule,
          "tag": tag,
          "kept n": kept["n"],
          "kept mean": kept["mean%"] / 100 * scale,
          "removed n": removed["n"],
          "removed mean": removed["mean%"] / 100 * scale,
          "removed stop%": (group.outcome[mask] == "sl").mean() * 100 if removed["n"] else np.nan,
          "edge": kept["mean%"] / 100 * scale - removed["mean%"] / 100 * scale,
          "edge H1": halves[0] * scale,
          "edge H2": halves[1] * scale,
          "days": days,
          "day edge": dedge * scale,
          "days +%": dpos,
          "weeks +": f"{round(wpos * weeks / 100)}/{weeks}" if weeks else "0/0",
          "edge random (same side)": rnd_edge * scale,
        }
      )
  results = pd.DataFrame(rows)
  results["enough"] = (results["kept n"] >= MIN_N) & (results["removed n"] >= MIN_N) & (results["days"] >= MIN_DAYS)
  results["PASS"] = (
    results.enough
    & (results["edge"] > 0)
    & (results["day edge"] > 0)
    & (results["edge"] > results["edge random (same side)"])
    & (results["edge H1"] > 0)
    & (results["edge H2"] > 0)
    & (results.tag != "random")
  )
  return results


OUTCOME_RULES = """outcome rules at each review (fixed 2026-09-28, before any result):
  matches its backtest within the error bars -> keep, docs say "confirmed live"
  below the backtest but inside the error bars -> keep running, extend the review once, no tuning
  clearly below (backtest outside the live CI) or no better than random -> one diagnosis: does live compute what the
    backtest computes (replay the live days)? if not, fix and restart the clock; if yes, the edge decayed: switch it
    off in the settings, mark it failed in README / CHANGELOG, add it to the closed list"""


def footprint_horizons(db: str, bn_db: str) -> None:
  """contested (4h big-move rate vs other volume switch-ons) and forced (60 min / 4h fade) at their own horizons,
  from fast_events and the binance 5m store"""
  if not bn_db or not os.path.exists(bn_db):
    print("\n(footprint horizons: no binance db given)")
    return
  with btcgate_db(f"file:{db}?mode=ro", uri=True) as conn:
    events = pd.read_sql(
      "select date, pair, layer from fast_events where layer in ('vol', 'fp_contested', 'forced_dump', 'forced_squeeze')",
      conn,
    )
  if events.empty:
    print("\n(footprint horizons: no events yet)")
    return
  events["date"] = pd.to_datetime(events["date"], utc=True, format="ISO8601")
  rows = []
  with btcgate_db(f"file:{bn_db}?mode=ro", uri=True) as conn:
    for pair, group in events.groupby("pair"):
      klines = pd.read_sql(
        "select date, open, high, low, close from kline where pair = ? and tf = '5m'", conn, params=(pair,)
      )
      if klines.empty:
        continue
      klines["date"] = pd.to_datetime(klines["date"], utc=True, format="ISO8601")
      klines = klines.set_index("date").sort_index()
      for event in group.itertuples():
        after = klines[klines.index > event.date]
        if len(after) < 48:
          continue  # needs 4 hours after the event
        entry_close, next_open = klines.close.asof(event.date), after.open.iloc[0]
        exc = max(after.high.iloc[:48].max() / entry_close - 1, 1 - after.low.iloc[:48].min() / entry_close)
        sign = -1 if event.layer == "forced_squeeze" else 1  # fade: long after a forced dump, short after a squeeze
        rows.append(
          {
            "layer": event.layer,
            "day": event.date.floor("1D"),
            "exc4h": exc,
            "fade60": sign * np.log(after.close.iloc[11] / next_open),
            "fade4h": sign * np.log(after.close.iloc[47] / next_open),
          }
        )
  results = pd.DataFrame(rows)
  if results.empty:
    print("\n(footprint horizons: nothing old enough yet)")
    return
  print("\n=== footprint at its own horizon (binance prices)")
  vol, con = results[results.layer == "vol"], results[results.layer == "fp_contested"]
  if len(con):
    print(
      f"  contested: n {len(con)} on {con.day.nunique()} days, big 4h move (>= 5 %) {(con.exc4h >= 0.05).mean() * 100:.1f} %"
      f" vs all volume switch-ons {(vol.exc4h >= 0.05).mean() * 100:.1f} % (backtest x1.2-1.3)"
    )
  for lab in ("forced_dump", "forced_squeeze"):
    forced = results[results.layer == lab]
    if len(forced):
      print(
        f"  {lab}: n {len(forced)} on {forced.day.nunique()} days, fade 60 min {forced.fade60.mean() * 1e4:+.1f} bp, 4 h {forced.fade4h.mean() * 1e4:+.1f} bp"
        " (backtest forced fade +13 bp / 60 min, vs +4.5 bp for chosen flow)"
      )


def main():
  os.makedirs(os.path.dirname(OUT), exist_ok=True)
  trades, roll = load(sys.argv[1] if len(sys.argv) > 1 else DB)
  trades["adj24"] = btc_adjusted(trades, roll)
  done = trades[trades.outcome.notna()]
  print(
    f"signals {len(trades)} (scored {len(done)}, waiting {trades.outcome.isna().sum()}), "
    f"{trades.date.min()} -> {trades.date.max()}, {trades.pair.nunique()} pairs"
  )
  missing = {
    column: f"{((done[column] == -9) | done[column].isna()).mean():.0%}"
    for column in ("c_turb", "c_trend", "c_direction", "btc_turb", "btc_trend")
  }
  print(f"state missing / warm-up (-9 or empty) share: {missing}")  # a rule on a missing state never fires
  adjusted = trades.dropna(subset=["adj24"])
  if len(adjusted):
    print("\n=== rough guide: 24h return in the trade's direction minus btc (% per signal)")
    by_tag = adjusted.groupby("tag").agg(
      n=("adj24", "size"),
      mean_pct=("adj24", lambda values: values.mean() * 100),
      beat_btc_pct=("adj24", lambda values: (values > 0).mean() * 100),
    )
    baseline = adjusted[adjusted.tag == "random"].groupby("side").adj24.mean()  # same-side random mean per trade
    by_tag["vs random (same side)"] = (adjusted.adj24 - adjusted.side.map(baseline)).groupby(adjusted.tag).mean() * 100
    print(by_tag.round(2).to_string())
    day = adjusted.assign(day=adjusted.date.dt.strftime("%Y-%m-%d")).pivot_table(
      index="day", columns="tag", values="adj24", aggfunc="mean"
    )
    print("\nper day (mean %, same market for every tag):")
    print((day * 100).round(2).to_string())
    if "random" in day.columns:
      print("\n=== by market day (the honest unit): each tag minus SAME-SIDE random, same day, btc-adjusted 24h")
      print(vs_random(adjusted, "adj24").round(2).to_string(index=False))
  if done.empty:
    print("nothing scored yet")
    trades.to_csv(OUT, index=False)
    return
  print("\n=== per tag (all scored trades)")
  by_tag = done.groupby("tag").agg(
    n=("ret", "size"),
    mean_pct=("ret", lambda values: values.mean() * 100),
    tp_pct=("outcome", lambda values: (values == "tp").mean() * 100),
    sl_pct=("outcome", lambda values: (values == "sl").mean() * 100),
  )
  print(by_tag.round(2).to_string())
  print("\n=== by market day: each tag minus SAME-SIDE random, same day, actual trade result (stop/target/24h)")
  print(vs_random(done, "ret").round(2).to_string(index=False))
  done = done.assign(r=done.ret / (2 * done.atr_pct))  # barrier units: +1 target, -1 stop (barriers are 2 atr)
  pd.set_option("display.width", 250)
  results = score(done)
  print("\n=== pre-registered rules (edge = kept mean - removed mean, % of price per trade)")
  print(results.round(3).to_string(index=False))
  print("\n=== same rules in barrier units (R = ret / 2 atr): a rule that only drops volatile coins scores 0 here")
  print(score(done, "r").round(3).to_string(index=False))
  r5_report(done)
  print(
    f"\nPASS needs: both groups >= {MIN_N} trades on >= {MIN_DAYS} market days, edge > 0 per trade AND per day,"
    " > same-side random's edge, > 0 in both halves. weeks + is information only."
  )
  aged = done.c_trend.notna() & (done.c_trend != -9)  # coin trend needs 200 daily candles
  print(
    f"\n=== coin-age split: R3 / R4 on coins with 200+ days only ({aged.sum()} scored);"
    f" newer coins ({(~aged).sum()}) have no coin trend, so R3 / R4 always keep them"
  )
  for col in ("ret", "r"):
    R34 = score(done[aged], col)
    print(f"({'% of price' if col == 'ret' else 'barrier units R'})")
    print(R34[R34.rule.str.startswith(("R3", "R4"))].round(3).to_string(index=False))
  print("\nper tag, newer coins vs 200+ days (mean % per trade):")
  age = done.assign(coins=np.where(aged, "200d+", "newer")).groupby(["tag", "coins"]).ret
  print(age.agg(n="size", mean_pct=lambda values: values.mean() * 100).unstack().round(2).to_string())
  footprint_horizons(sys.argv[1] if len(sys.argv) > 1 else DB, sys.argv[2] if len(sys.argv) > 2 else BN_DB)
  if "src" in trades.columns and trades.src.notna().any():  # signal source split (2.20+)
    print("\n=== by signal source (binance twin vs the bot's exchange)")
    print(trades.groupby(["tag", "src"]).size().unstack(fill_value=0).to_string())
  counts = trades.groupby("tag").size()
  print("\n=== review schedule (read a tag only from its date)")
  for tag, when in REVIEW.items():
    print(f"  {tag:18} {int(counts.get(tag, 0)):5} signals so far, review {when}")
  print("\n" + OUTCOME_RULES)
  results.to_csv(OUT, index=False)


if __name__ == "__main__":
  main()
