"""scheduled macro events known in advance, fomc decisions flag the 24h after the statement (bigger moves every year)"""

from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

# scheduled fomc decision days (federalreserve.gov), statement at 14:00 new york time. add each new year's dates
FOMC_DATES = (
  "2020-01-29 2020-04-29 2020-06-10 2020-07-29 2020-09-16 2020-11-05 2020-12-16 "
  "2021-01-27 2021-03-17 2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15 "
  "2022-01-26 2022-03-16 2022-05-04 2022-06-15 2022-07-27 2022-09-21 2022-11-02 2022-12-14 "
  "2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 2023-11-01 2023-12-13 "
  "2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18 "
  "2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10 "
  "2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 2026-12-09 "
  "2027-01-27 2027-03-17 2027-04-28 2027-06-09 2027-07-28 2027-09-15 2027-10-27 2027-12-08"
).split()


def btcgate_fomc_times() -> pd.DatetimeIndex:
  """statement times in utc (daylight saving handled)"""
  new_york = ZoneInfo("America/New_York")
  return pd.DatetimeIndex(
    [pd.Timestamp(f"{date} 14:00").tz_localize(new_york).tz_convert("UTC") for date in FOMC_DATES]
  )


def btcgate_fomc_flag(index: pd.DatetimeIndex, hours: int = 24, prefix: str = "btcgate_") -> pd.DataFrame:
  """fomc = 1 from the statement to +hours, fomc_hours = hours until the next statement (known in advance)"""
  times = pd.DatetimeIndex(index)
  if times.tz is None:
    times = times.tz_localize("UTC")
  t_ns = times.as_unit("ns").asi8
  events_ns = btcgate_fomc_times().as_unit("ns").asi8
  n_before = np.searchsorted(events_ns, t_ns, side="right")  # events at or before t: events_ns[n_before - 1]
  last = np.where(n_before > 0, events_ns[np.maximum(n_before - 1, 0)], np.iinfo(np.int64).min)
  upcoming = np.where(
    n_before < len(events_ns), events_ns[np.minimum(n_before, len(events_ns) - 1)], np.iinfo(np.int64).max
  )
  hour_ns = 3_600_000_000_000
  flag = ((t_ns - last) < hours * hour_ns) & (n_before > 0)
  to_next = np.where(n_before < len(events_ns), (upcoming - t_ns) / hour_ns, np.nan)
  return pd.DataFrame({prefix + "fomc": flag.astype("int8"), prefix + "fomc_hours": to_next}, index=index)


def btcgate_us_open_flag(index: pd.DatetimeIndex, prefix: str = "btcgate_") -> pd.DataFrame:
  """us_open = 1 on weekdays 13:00-16:00 utc (the us session open): big 4h moves 1.2-1.6x as likely. known in advance"""
  times = pd.DatetimeIndex(pd.to_datetime(index, utc=True))
  flag = (times.dayofweek < 5) & (times.hour >= 13) & (times.hour < 16)
  return pd.DataFrame(
    {prefix + "us_open": flag.astype("int8")}, index=index.index if hasattr(index, "index") else None
  )
