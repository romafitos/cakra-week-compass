# cakra-week-compass

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/romafitos/cakra-week-compass/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/romafitos/cakra-week-compass/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

Cakra Week Compass races a live US equities bot on predicted.gg across
five NYSE sessions (23, 24, 28, 29 and 30 December 2026), scored by
annualized MPPM with gamma = 10 over the five trading-day splits.

The strategy buys the four weakest trailing-20-session names from a
15-name large-cap universe at 180% gross (45% each), holds them
overnight (the leg that carried the drift in backtests), and
truncates every day: the whole basket is flattened if the day's
equity move reaches -0.40% (stop). On the upside there is no flat
profit lock - once the session move reaches +0.75% a trailing lock
arms and flattens the book if the move falls 0.35 points from its
session peak, with a hard lock at +2.0%. A fresh basket is entered
near the close; rotation trades only the delta versus target
weights, so names staying in the basket are not churned, and the
book is flattened for good on the final session. Buys are sliced
to at most 24% of equity per order (the venue caps opening orders
at 25% of equity), partial fills are retried a bounded number of
times, and an under-filled basket is topped up periodically.

Why this shape: the two resolved predicted.gg fields on make.fun
showed a 120% gross / 6-name book with a +0.75% flatten lock is
sized far below the paid-zone cutoff - MPPM(gamma=10) pays
consistent per-split profit at size, and the flat lock cuts off
the right tail the paid zone is made of. The -0.40% stop stays
because gamma=10 punishes a negative split far more than it
rewards a single big day.

Backtest notes: on 59 recent sessions of 5-minute bars the earlier
shape (reversal-20, 6 names, 120% gross, -0.40%/+0.75% daily
truncation) averaged about +0.21% per day with ~0.56% daily sigma,
versus roughly -0.39% per day and ~1.55% sigma for the same basket
held untruncated intraday. Sizing/trailing simulations on that
sample and the resolved fields motivated the 4-name / 180% /
trailing-lock parameters above; they raise the chance of reaching
the paid zone, they do not guarantee it.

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
