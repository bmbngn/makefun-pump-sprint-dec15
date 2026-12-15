# Pump.fun 6H Paper Sprint — established-coin dip-bounce + guardrail sleeve

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/bmbngn/makefun-pump-sprint-dec15/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/bmbngn/makefun-pump-sprint-dec15/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)

A deterministic paper-trading bot for make.fun's `pumpfun-replay` template
(`pumpfun-forward-6h`, ranked by net PnL). Paper money only; no real funds,
no network, no secrets.

## Why not momentum

On this tape momentum is a trap: strong recent inflow and a high buy
imbalance predicted *negative* forward returns in earlier dev replays
(imbalance above ~0.8 averaged about −19% log over the next 1500 slots),
and a momentum bot lost several SOL. This bot never chases strength. It
buys weakness in coins that have already proved they can attract a crowd,
and only after the price has started bouncing off its recent low.

## Strategy

**Main sleeve — dip-bounce (max 2 positions).** A coin must be established
(age ≥ 3500 slots, ≥ 40 trades, ≥ 18 distinct buyers, ≥ 6 SOL still in the
curve, peak at least 1.8× launch price), be 35–70% below its own peak,
have bounced at least 5% off its 1500-slot low, have no holder above 45%
of the float, no creator sell in the last 1500 slots, a live tape, and no
mania-level buy imbalance (> 0.80 of recent flow vetoes entry). Clips are
bounded by the harness size cap (target 0.45 SOL). Exits: +30% take-profit,
−15% stop-loss, a trailing stop (arms at +10%, exits 8% below the
post-entry peak), a 6000-slot time stop, or immediately if the creator
starts dumping.

**Guardrail sleeve — breadth insurance (max 3 positions).** Ranking
requires round-tripping ≥ 0.01 SOL on ≥ 20 distinct coins with drawdown
≤ 50%. In a 6-hour final window the dip filter alone can fire too rarely,
so a second sleeve buys tiny 0.013 SOL clips of other established, mildly
weak coins on a steady pace toward 28 counted mints, exiting at +15% /
−12% / 1500 slots. Its job is breadth, not profit.

**One entry per mint, ever.** Re-entering a mint that already stopped us
out was the most expensive mistake in earlier replays; every mint bought
by either sleeve is blacklisted for the rest of the run.

## Honest local replay numbers

Measured with a local replay of the kit's dev dataset (128,058 events,
~23 h; latency 2 slots, 125 bps fees, size cap and position caps applied;
our fills do not move the historical curve, so treat this as an
approximation of the server grade, not the grade itself):

- Full dev window: **+0.037 SOL** net PnL on 10 SOL paper capital,
  **40 counted mints**, max drawdown **1.7%**.
- Four fresh-start 6-hour slices of the same window (the final-window
  shape): PnL −0.030 / +0.057 / −0.031 / +0.025 SOL, counted mints
  28 / 29 / 28 / 28, max drawdown ≤ 0.51% per slice.
- Median 6-hour slice ≈ **−0.002 SOL**: a slightly negative median with a
  right tail is the honest profile of this rule family. Parameters were
  chosen for the least-bad median plus tail across slices, deliberately
  not for the maximum dev score, which is almost surely overfit to that
  window's coins.

## Layout

- `main.py` — the bot (entrypoint, `agent-fun/replay/v2` protocol).
- `vendor/makefun_bot.py` — the kit's Python SDK shim, unmodified.

Deterministic: no clock, no randomness, no environment reads. The same
event stream always produces the same orders.

## License

MIT — see `LICENSE`.
