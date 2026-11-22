"""coin scanner: the labels a public 'coin risk scanner' posts (pump, volatile, slow pump, slow bleed, approaching the
pairlist), with what was actually measured after each one, plus a blacklist 'recovery' list. Information only: it never
trades, locks or edits a blacklist. Label thresholds are fixed because they are what was tested (lab scanner/)."""

from __future__ import annotations

import html
import re

import numpy as np
import pandas as pd

PUMP, VOLATILE, SLOW_PUMP, SLOW_BLEED = 0.35, 0.55, 0.50, -0.20  # their thresholds: 24h, 24h high/low, 7d, 7d
APPROACH_RANKS, APPROACH_CLIMB = 1.5, 20  # within 1.5x the pairlist's last rank, climbed 20+ places in ~24 h
APPROACH_MIN_VOL = 0.5  # and at least half the 24h volume of the coin at the pairlist's last rank
CUTOFF_PCT = 0.95  # the pairlist's last rank = its 95th percentile rank, not its single worst pair
REPEAT_HOURS = 24
STEADY, CHOPPY = 0.6, 0.3  # Kaufman efficiency ratio of the last 7 daily steps
STRUCTURAL = re.compile(r"^(USD.*|.*USD[CTE]?|DAI|EUR.*|GBP|TRY|BRL|PAXG|XAUT|.*(UP|DOWN|BULL|BEAR)|[0-9]+[LS])$")

# lab scanner/scan_verdicts.csv (2021-26, Binance perps, 7 day excess return vs the market). None = no reliable
# follow-through; each entry: (measured text, standards passed). Study 2026-10-02: no label passed 2/2/2.
EVIDENCE: dict[str, tuple[str, str] | None] = {
  "PUMP": None,
  "VOLATILE": None,
  "SLOW_PUMP": None,
  "SLOW_BLEED": None,
  "APPROACHING": None,
}
NO_EFFECT = "no reliable follow-through (tested 2021-26)"
# lab scanner/history.py: 7 days after each label, binance perps 2024-01..2026-09 (APPROACHING = newly in the top volume
# ranks after 30 days outside): % that fell, their average fall, % that rose, their average rise
HISTORY = {"PUMP": ("pumps", 69, -21, 31, 42), "VOLATILE": ("swings like this", 52, -23, 48, 26),
           "SLOW_PUMP": ("7 day runs like this", 62, -19, 38, 32), "SLOW_BLEED": ("7 day slides like this", 50, -11, 50, 13),
           "APPROACHING": ("coins climbing into the top volume ranks", 58, -12, 42, 20)}
ICON = {"PUMP": "🚀", "VOLATILE": "⚡", "SLOW_PUMP": "📈", "SLOW_BLEED": "📉", "APPROACHING": "👀"}


def btcgate_scan_labels(r24: float, spread24: float, r7: float, approaching: bool) -> list[str]:
  """their five labels; SLOW_PUMP is not repeated when the same move already shows as a 24 h PUMP"""
  out = []
  if r24 >= PUMP:
    out.append("PUMP")
  if spread24 >= VOLATILE:
    out.append("VOLATILE")
  if r7 >= SLOW_PUMP and "PUMP" not in out:
    out.append("SLOW_PUMP")
  if r7 <= SLOW_BLEED:
    out.append("SLOW_BLEED")
  if approaching:
    out.append("APPROACHING")
  return out


def btcgate_scan_cutoff(listed_ranks: list[int], total: int) -> int:
  """the pairlist's last volume rank. One whitelisted pair with a missing or stale ticker volume used to set it alone
  (03/10: '#463' for a pairlist ending near #229), stretching APPROACHING down to $0 tickers"""
  ranks = sorted(listed_ranks)
  return ranks[max(int(np.ceil(CUTOFF_PCT * len(ranks))) - 1, 0)] if ranks else total


def btcgate_scan_approaching(rank: int, rank_before: int | None, cutoff: int, listed: bool,
                             vol: float | None = None, cutoff_vol: float | None = None) -> bool:
  """not in the pairlist yet, within APPROACH_RANKS of its last rank, climbing fast, and trading at least
  APPROACH_MIN_VOL of the volume at that rank (when given)"""
  enough = cutoff_vol is None or (vol or 0) >= APPROACH_MIN_VOL * cutoff_vol
  return (not listed and rank_before is not None and rank <= cutoff * APPROACH_RANKS
          and rank_before - rank >= APPROACH_CLIMB and enough)


def btcgate_scan_size_shape(daily_close: pd.Series) -> tuple[float, float]:
  """(percentile of the latest 7 day return among the coin's own 7 day returns of the past year, efficiency ratio of the
  last 7 daily steps); NaN when there is too little history (90 days for the percentile)"""
  closes = daily_close.dropna().to_numpy(float)
  if len(closes) < 8:
    return np.nan, np.nan
  steps = np.abs(np.diff(closes[-8:])).sum()
  efficiency = abs(closes[-1] - closes[-8]) / steps if steps > 0 else np.nan
  returns_7d = closes[7:] / closes[:-7] - 1
  past = returns_7d[-366:-1]
  pct = float((past < returns_7d[-1]).mean()) if len(past) >= 90 else np.nan
  return pct, float(efficiency)


def btcgate_scan_shape_text(pct: float, er: float) -> str:
  if not np.isfinite(pct) or not np.isfinite(er):
    return ""
  size = f"top {max(1, round(100 * (1 - pct)))} %" if pct >= 0.5 else f"bottom {max(1, round(100 * pct))} %"
  shape = "steady" if er >= STEADY else "choppy / one spike" if er < CHOPPY else "mixed"
  return f"📊 7d move in the {size} for this coin, {shape} (ER {er:.2f})"


def btcgate_scan_reason(label: str, r24: float, spread24: float, r7: float, rank: int, cutoff: int) -> str:
  what = {
    "PUMP": f"{r24 * 100:+.1f} % in 24h",
    "VOLATILE": f"{spread24 * 100:.0f} % high/low spread in 24h",
    "SLOW_PUMP": f"{r7 * 100:+.1f} % over 7 days",
    "SLOW_BLEED": f"{r7 * 100:+.1f} % over 7 days",
    "APPROACHING": f"volume rank #{rank}, your pairlist ends at #{cutoff}",
  }[label]
  evidence = EVIDENCE.get(label)
  return f"{what} — {evidence[0]} ({evidence[1]})" if evidence else what


def btcgate_scan_history(label: str) -> str:
  """what followed this label in 2024-26, '' when not measured"""
  history = HISTORY.get(label)
  if not history:
    return ""
  noun, fell, fell_avg, rose, rose_avg = history
  return f"📉 past {noun} (2024-26): {fell} % fell over the next week (avg {fell_avg} %), {rose} % rose (avg +{rose_avg} %)"


def btcgate_scan_known(risk_prob: float, dir_why: str, warn_why: str) -> list[str]:
  """what BTCGate's tested layers say about the coin now: big-move risk, a fast direction lean or absorb in the last 24 h"""
  out = []
  if np.isfinite(risk_prob):
    out.append(f"⚡ big-move risk {risk_prob * 100:.0f} % in the next 4h (usual ~11 %)")
  if dir_why == "catchup":
    out.append("🟢 leans up: it lagged BTC while BTC is rising, and buyers just stepped in with a volume spike")
  elif dir_why == "catchup_base":
    out.append("🟢 leans up: it lagged BTC while BTC is rising, buyers just stepped in, and it already bounced off its monthly low")
  if warn_why == "absorb":
    out.append("⚠️ absorb (information only, failed its test): BTC is weak, heavy volume near its monthly low, but the price is not rising")
  return out


def btcgate_scan_new(found: dict[str, list[str]], seen: dict[tuple[str, str], pd.Timestamp], now: pd.Timestamp) -> dict[str, list[str]]:
  """only coin / label pairs not posted in the last REPEAT_HOURS"""
  cut = now - pd.Timedelta(hours=REPEAT_HOURS)
  out = {}
  for coin, labels in found.items():
    fresh = [lab for lab in labels if seen.get((coin, lab), cut - pd.Timedelta(seconds=1)) < cut]
    if fresh:
      out[coin] = fresh
  return out


def btcgate_blacklisted(pair: str, patterns: list[str]) -> bool:
  """freqtrade blacklist entries are regular expressions matched against the whole pair"""
  for pat in patterns:
    try:
      if re.fullmatch(pat, pair):
        return True
    except re.error:
      if pat == pair:
        return True
  return False


def btcgate_blacklist_reviewable(pair: str, patterns: list[str], max_names: int = 10) -> bool:
  """blacklisted ONLY by targeted entries (a short list of named coins, no wildcard): someone blocked those coins for a
  reason that can be reviewed. Category entries (all stocks, stablecoins, fiat, fan tokens, leveraged tokens, long
  junk lists) are policy and never offered"""
  hits = []
  for pat in patterns:
    try:
      if re.fullmatch(pat, pair):
        hits.append(pat)
    except re.error:
      if pat == pair:
        hits.append(pat)
  if not hits:
    return False
  for pat in hits:
    names = pat.split("/")[0]
    if re.search(r"\.[*+{?]", names) or len(names.strip("()").split("|")) > max_names:
      return False
  return True


def btcgate_rsi(close: pd.Series, n: int = 14) -> pd.Series:
  delta = close.diff()
  gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
  loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
  return 100 - 100 / (1 + gain / loss)


def btcgate_recovery_checks(h1: pd.DataFrame, d1: pd.DataFrame) -> dict[str, bool]:
  """the 8 recovery checks on CLOSED candles only (h1 / d1: date, open, high, low, close, the forming one dropped)"""
  close_1h, close_1d, open_1d = h1["close"], d1["close"], d1["open"]
  last = float(close_1h.iloc[-1])
  return {
    "rsi_1d_45_68": 45 <= float(btcgate_rsi(close_1d).iloc[-1]) <= 68,
    "rsi_1h_lt_72": float(btcgate_rsi(close_1h).iloc[-1]) < 72,
    "close_gt_ema200_1h": last > float(close_1h.ewm(span=200, adjust=False).mean().iloc[-1]),
    "close_gt_ema200_1d": last > float(close_1d.ewm(span=200, adjust=False).mean().iloc[-1]),
    "dd60_lt_40": last / float(d1["high"].tail(60).max()) - 1 > -0.40,
    "green_ge_4of7": int((close_1d.tail(7) > open_1d.tail(7)).sum()) >= 4,
    "r7d_m5_p35": -0.05 <= last / float(close_1d.iloc[-8]) - 1 <= 0.35,
    "r24_m5_p15": -0.05 <= last / float(close_1h.iloc[-25]) - 1 <= 0.15,
  }


CHECK_NAMES = {"rsi_1d_45_68": "daily RSI 45-68", "rsi_1h_lt_72": "hourly RSI under 72", "close_gt_ema200_1h": "above hourly EMA200",
               "close_gt_ema200_1d": "above daily EMA200", "dd60_lt_40": "less than 40 % under its 60 day high",
               "green_ge_4of7": "4+ green days of the last 7", "r7d_m5_p35": "7 day move -5 to +35 %", "r24_m5_p15": "24h move -5 to +15 %"}
OFF_AT, REVIEW_AT = 8, 6  # all 8 pass: could come off; 6-7: close, review; fewer: not listed


def btcgate_recovery_text(coin: str, vol: float, r7: float, r30: float, checks: dict[str, bool]) -> str:
  """one blacklisted coin, '' unless it passes at least REVIEW_AT checks: verdict, volume, moves, the failed checks"""
  passed = sum(checks.values())
  if passed < REVIEW_AT:
    return ""
  verdict = f"✅ could come off ({passed}/8 checks)" if passed >= OFF_AT else f"🟡 close, needs review ({passed}/8 checks)"
  moves = " · ".join(f"{label} {move * 100:+.1f} %" for label, move in (("7d", r7), ("30d", r30)) if np.isfinite(move))
  lines = [f"\n🪙 <b>{html.escape(coin)}</b> — {verdict}", f"  💰 ${vol / 1e6:.1f}M vol (24h)"]
  lines += [f"  📈 {moves}"] if moves else []
  lines += [f"  ❌ {CHECK_NAMES.get(check, check)}" for check, ok in checks.items() if not ok]
  return "\n".join(lines)


def btcgate_scan_text(rows: list[dict], now: pd.Timestamp, full: bool = False) -> str:
  """rows: coin, labels, vol, rank, listed, reasons, known (tested layers), extras (lists) -> one telegram message.
  each label's 2024-26 history line; 'no reliable follow-through' only when nothing at all is known"""
  if not rows:
    return ""
  head = f"🔍 BTCGate scan — {now:%Y-%m-%d %H:%M} UTC — {'everything flagged now' if full else 'only new coins'}"
  out = [head]
  for row in rows:
    where = "📌 IN YOUR PAIRLIST" if row["listed"] else f"rank #{row['rank']}"
    labels = ", ".join(f"{ICON.get(lab, '')} {lab}".strip() for lab in row["labels"])
    out += [f"\n🪙 <b>{html.escape(row['coin'])}</b> — {where}", f"  {labels}", f"  💰 ${row['vol'] / 1e6:.0f}M vol (24h)"]
    history = [btcgate_scan_history(lab) for lab in row["labels"]]
    known = row.get("known", [])
    if not known and not any(history) and not any(EVIDENCE.get(lab) for lab in row["labels"]):
      known = [NO_EFFECT]
    out += [f"  ↳ {line}" for line in row["reasons"] + history + known + row["extras"] if line]
  return "\n".join(out)
