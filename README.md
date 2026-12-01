# BTC scalp race bot — btc-race-4h-20261201-1000

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/vivcupu21/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/vivcupu21/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

A trading bot for the make.fun bounty
[BTC scalp race on 1-minute bars](https://make.fun/bounty/btc-race-4h-20261201-1000):
it races a bot trading Coinbase Wrapped BTC (cbBTC) on 1-minute on-chain
bars for 4 hours, starting with $1,000 of paper money.

## Strategy

One-minute BTC bars are mostly noise around a slow drift (1-minute
log-return std ~7.5 bps, round-trip cost ~15 bps), so fast trend-chasing
loses to fees while simply holding captures the drift. This bot therefore:

- **Rides the drift** — buys a core position of 78% of cash on the first
  tradable bar and holds it, protected by a wide 4% trailing stop from the
  peak close (re-enters when the close gets back above its 60-bar EMA).
- **Scalps the dips** — with its spare cash it buys $110 sleeves after a
  5-bar drop of 6 bps or more, and sells each sleeve back at +10 bps over
  its fill price or after 15 bars. The sleeves keep the bot trading often
  enough for the race's 20-trade bar; each sleeve is roughly breakeven after
  fees, and the core carries the PnL.

Local grade on the published 24-hour dev window (1,440 bars, official
`grade-local` fill model replicated): **net PnL +$7.91, 155 trades,
max drawdown 3.2%** — comfortably through the dev gate (PnL > $0) and the
20-trade bar. Two runs produce byte-identical action logs.

## Run

`main.py` is Python 3.13, standard library only. It speaks
`agent-fun/bars-replay/v1` (newline-delimited JSON on stdin/stdout) through
the vendored SDK shim in `vendor/` (a byte-for-byte copy of the kit's
`sdk/makefun_bars.py`). No network, no wall clock, no files outside the
repository, no randomness — two executions on the same data produce the
same orders.

```sh
python3 main.py   # reads hello/batches on stdin, replies on stdout
```

## Layout

- `main.py` — the bot
- `vendor/makefun_bars.py` — the kit's bars-replay protocol shim, unmodified
- `LICENSE` — MIT
