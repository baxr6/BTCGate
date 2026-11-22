"""download the coin metrics daily closes for run_demo"""

import os

import pandas as pd

URL = "https://raw.githubusercontent.com/coinmetrics/data/master/csv/{sym}.csv"
os.makedirs("data", exist_ok=True)
for sym in ["btc", "eth", "xrp", "ltc", "ada", "doge"]:
  daily = pd.read_csv(URL.format(sym=sym), parse_dates=["time"])
  col = "PriceUSD" if "PriceUSD" in daily.columns else "ReferenceRateUSD"
  daily = daily[["time", col]].dropna().rename(columns={"time": "date", col: "close"})
  daily.to_csv(f"data/{sym}_daily_coinmetrics.csv", index=False)
  print(sym, daily["date"].min().date(), daily["date"].max().date(), len(daily))
