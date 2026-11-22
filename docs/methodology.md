# How BTCGate is tested

Every column in BTCGate carries a status (✅ confirmed, 🧪 forward test, ⚠️ weaker evidence, ❌ no effect). This page
explains what stands behind those labels, so you can judge them yourself.

## 1. Rules first, data second

Each test is written down before it runs: the claim, the data, the statistic and the pass bar. Nothing is changed after
the results are seen; a changed test is a new test, counted as such. Choices the plan did not foresee (how to treat a data
gap, for example) are written into the plan before the first run.

## 2. Built on one period, checked on others

- Rules are built on a fit period: 15 large coins, 2021-2023.
- They are then checked once, unchanged, on later data (the same coins, 2024-2026) and on coins that were never used to
  build them (2021-2026).
- A result counts only if it holds in every check, with the same sign.
- An effect that is about the whole market (rather than one coin) needs unseen time, not just unseen coins, because new
  coins on the same days share the same market.

## 3. The unit is the market day

All coins on the same day share one market, so thousands of bars on one day are not thousands of independent results.
Statistics are computed per UTC day and then averaged over days. Rare blow-ups (liquidations) are counted per coin-day
event, because one squeeze can hit many entries at once.

## 4. Always against chance and a plain baseline

- Chance: the same test on shuffled labels or random days shows what luck alone produces.
- Baseline: a risk column must beat plain recent volatility (moving markets keep moving). A column that only restates
  "it is already volatile" is reported as such.
- Size as well as significance: with millions of bars tiny effects become "significant", so every result is also given
  in units that matter (%, lift, how many big moves it catches, costs).

## 5. The statistics

| question | statistic | pass |
|---|---|---|
| does a signal predict returns? | information coefficient per day: rank correlation (Spearman), or Pearson trimmed at 1 % / 99 % when the size of the signal carries the information (stated before the run); t with Newey-West errors | t >= 2 with the same sign in every check |
| does a risk column predict big moves? | ROC-AUC and PR-AUC, gain over the volatility baseline with a confidence interval from resampling whole days | interval above 0 in every check |
| are its probabilities better? | Diebold-Mariano test on the log-loss (and Brier) difference, per day, Newey-West t; calibration table | t >= 2 in every check |
| an event (lock, unlock, hack) | return after the event vs the same coin on random days at least 14 days from any event | below the random days, p < 0.05, in the later check |

When one study holds many tests, adjusted results (Holm or Benjamini-Hochberg) are reported as well.

## 6. No look-ahead

- Every threshold, scale or fit uses only data that existed at the time (trailing windows, refreshed daily).
- Each column has a test that its past values do not change when later data is added (`tests/`).
- The live monitor and the research code are compared event by event (parity) before a column is trusted.

## 7. What the labels do not promise

A ✅ means the information is real on data it was not built on. It does not mean it improves every strategy: a risk
label can help a leveraged short and hurt a trend follower that earns its money in big moves. Test a column on your own
strategy before relying on it, with a real backtest, against random changes of the same size.
