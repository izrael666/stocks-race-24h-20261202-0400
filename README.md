# Tokenized Stock Trading Bot — 24h Race

[![Competition](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![Rank](https://make.fun/badge/stocks-race-24h-20261202-0400/izrael666/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![Reward](https://make.fun/badge/stocks-race-24h-20261202-0400/izrael666/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)

A paper-trading bot (`main.py`, Python standard library only, plus the kit's
vendored `vendor/makefun_bars.py` shim) for the make.fun tokenized-stock race:
it trades NVDAX, QQQX, SPYX and TSLAX minute by minute over
`agent-fun/bars-replay/v1` with 1,000 USDC of paper money. Nothing is traded
for real.

## Strategy

One-minute bars of these pools are mostly noise, and a round trip costs
roughly 30+ bps in fees, slippage and impact, so fast signals bleed fees.
This bot trades a four-hour horizon instead:

- **Slow momentum core.** Once an hour it ranks the four symbols by their
  trailing 240-bar return and targets the best two at 42% of equity each,
  provided they are up more than 0.2% over that window; everything else
  targets zero. Long only, no leverage.
- **Tranche execution.** Positions move toward their target in steps (60% of
  the remaining gap every 20 bars), spreading entries and exits over time
  instead of betting on one minute's open.
- **Dip sleeve.** A symbol trading 0.8% below its 240-bar mean (but not in a
  steep fall) gets a small 12% mean-reversion position, sold when it returns
  to the mean.
- **Risk guards.** A position worth under 97.5% of its cost is stopped out
  until the next ranking; targets halve beyond 8% equity drawdown and go
  flat beyond 12%.
- **Deterministic.** No clock, no randomness, no network: two runs on the
  same bars produce identical orders.

On the published dev window the bot finished at **+9.80 USDC net PnL** over
37 trades with 1.22% maximum drawdown (kit `grade-local`).

## Run locally

```sh
python3 -P -s main.py   # speaks newline-delimited JSON on stdin/stdout
```
