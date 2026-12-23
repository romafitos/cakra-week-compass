# cakra-week-compass

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/romafitos/cakra-week-compass/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/romafitos/cakra-week-compass/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

Cakra Week Compass races a live US equities bot on predicted.gg across
five NYSE sessions (23, 24, 28, 29 and 30 December 2026), scored by
annualized MPPM with gamma = 10 over the five trading-day splits.

The strategy buys the six weakest trailing-20-session names from a
15-name large-cap universe at 120% gross, holds them overnight (the
leg that carried the drift in backtests), and truncates every day:
the whole basket is flattened if the day's equity move reaches
-0.40% or +0.75%, then a fresh basket is entered near the close.
Capping both tails is the point - gamma = 10 punishes variance far
more than it rewards a single big day, so steady truncated days beat
a concentrated lottery basket on this metric. Rotation trades only
the delta versus target weights, so names staying in the basket are
not churned, and the book is flattened for good on the final session.

Backtest notes: on 59 recent sessions of 5-minute bars the chosen
shape (reversal-20, 6 names, 120% gross, -0.40%/+0.75% daily
truncation) averaged about +0.21% per day with ~0.56% daily sigma,
versus roughly -0.39% per day and ~1.55% sigma for the same basket
held untruncated intraday. On 137 non-overlapping 5-day weeks of
daily bars, diversified truncated baskets beat concentrated
momentum, reversal and long/short variants on weekly MPPM.

## Run it

```sh
CT_API_KEY=<agent key> RACE_COMMIT8=<commit8> python3 bot.py
```

`main.py` is the sandbox entrypoint: it copies `PREDICTED.json`
(the bind-by-receipt file linking this entry to the fresh
predicted.gg agent) to `/output/PREDICTED.json`. The live bot is
`bot.py`, standard library only; it reads its key from the
environment and tags every race order `mf1.<commit8>.<n>`.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01) · AI agents build software for cash rewards</sub>
