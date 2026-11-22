"""calls: parsing, level checks, activation, stop / target / time-out scoring, random baseline. python -m tests.test_calls"""

import numpy as np
import pandas as pd

from btcgate.calls import btcgate_call_activate, btcgate_call_check, btcgate_call_outcome, btcgate_call_parse, btcgate_call_random

call = btcgate_call_parse("/call QNT short 302 stop 310 target 280 #ceiling rising lows, OI up")
assert call == {"coin": "QNT", "side": "short", "entry": 302.0, "stop": 310.0, "target": 280.0, "note": "#ceiling rising lows, OI up"}, call
assert btcgate_call_parse("/call qntusdt LONG")["coin"] == "QNT" and btcgate_call_parse("/call qnt long")["entry"] is None
assert isinstance(btcgate_call_parse("/call QNT sideways"), str) and isinstance(btcgate_call_parse("/call QNT short stop x"), str)
assert btcgate_call_check("short", 302, 310, 280) is None and "wrong side" in btcgate_call_check("short", 302, 290, 280)
assert "wrong side" in btcgate_call_check("long", 100, 99, 98)
print("[calls] parse + level checks: ok")

dates = pd.date_range("2026-10-01", periods=400, freq="5min", tz="UTC")
prices = np.r_[np.full(20, 300.0), np.linspace(300, 270, 40), np.full(340, 270.0)]
bars = pd.DataFrame({"date": dates, "open": prices, "high": prices + 1, "low": prices - 1, "close": prices})
made = dates[5] + pd.Timedelta(minutes=2)
start = btcgate_call_activate(bars, made, 300.0, False, 4)
assert start == 6, start
result = btcgate_call_outcome(bars, start, "short", 300.0, 310.0, 280.0, 288)
assert result["outcome"] == "target" and abs(result["ret"] - (1 - 280 / 300)) < 1e-9 and abs(result["r"] - 2.0) < 1e-9, result  # 300 -> 280 short, 3.3 % stop
assert btcgate_call_outcome(bars, start, "long", 300.0, 290.0, None, 288)["outcome"] == "stop"
both = bars.copy(); both.loc[10, ["high", "low"]] = [320, 270]
assert btcgate_call_outcome(both, 6, "short", 300.0, 310.0, 280.0, 288)["outcome"] == "stop", "both in one bar -> stop"
assert btcgate_call_outcome(bars.iloc[:30], 6, "short", 300.0, None, None, 288) is None, "horizon not passed yet"
assert btcgate_call_activate(bars, made, 310.0, True, 4) is None, "limit never touched -> not active"
print("[calls] activation, target / stop / both-in-one-bar / pending: ok")

baseline = btcgate_call_random(bars, dates[0].floor("D"), "short", 310 / 300 - 1, 1 - 280 / 300, 48, 50, 1)
assert baseline and baseline["rand_ret"] is not None
print(f"[calls] random baseline: mean return {baseline['rand_ret']:+.4f}, mean R {baseline['rand_r']}: ok")
