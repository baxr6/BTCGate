"""calendar flags known in advance: us open window, big token unlocks (python -m tests.test_calendar)"""

import pandas as pd

from btcgate import btcgate_unlock_flag, btcgate_unlock_parse, btcgate_us_open_flag

stamps = lambda *values: pd.Series(pd.to_datetime(list(values), utc=True))  # noqa: E731

# us open: weekdays 13:00-16:00 utc, weekends never
us_open = btcgate_us_open_flag(
  stamps("2026-09-28 12:55", "2026-09-28 13:00", "2026-09-28 15:55", "2026-09-28 16:00", "2026-09-27 14:00")
)
assert us_open.btcgate_us_open.tolist() == [0, 1, 1, 0, 0], us_open.btcgate_us_open.tolist()
print("[calendar] us open: weekdays 13-16 utc only")

# unlock parse: size vs the unlocked supply just before the day, cliff only, big coins skipped
day = int(pd.Timestamp("2026-03-16", tz="UTC").timestamp())
files = [
  {
    "slug": "a",
    "ids": [1],
    "supply": [[day - 86400, 1000.0], [day, 1100.0]],
    "events": [
      {"unlockType": "cliff", "timestamp": day, "noOfTokens": [60]},
      {"unlockType": "linear", "timestamp": day, "noOfTokens": [500]},
    ],
  },
  {
    "slug": "b",
    "ids": [2],
    "supply": [[day - 86400, 1000.0]],
    "events": [{"unlockType": "cliff", "timestamp": day, "noOfTokens": [90]}],
  },
]
events = btcgate_unlock_parse(files, {"1": "ARB", "2": "ETH"}, {})
assert events.coin.tolist() == ["ARB"] and abs(events["size"].iloc[0] - 0.06) < 1e-9, events
print("[calendar] unlock parse: cliff only, size vs prior supply, ETH skipped")

# unlock flag: [day - 7d, day + 1d), small unlocks ignored, 1000x prefix
events = pd.concat(
  [
    events,
    pd.DataFrame({"coin": ["ARB"], "day": [pd.Timestamp("2026-03-20", tz="UTC")], "size": [0.02], "slug": ["a"]}),
  ]
)
dates = stamps("2026-03-08 23:55", "2026-03-09 00:00", "2026-03-16 23:55", "2026-03-17 00:00", "2026-03-19 00:00")
flags = btcgate_unlock_flag(dates, "1000ARB", events)
assert flags.btcgate_unlock.tolist() == [0, 1, 1, 0, 0], flags.btcgate_unlock.tolist()
assert abs(flags.btcgate_unlock_days.iloc[0] - 7.0035) < 1e-3
print("[calendar] unlock flag: 7 days before -> the day after, big unlocks only")
