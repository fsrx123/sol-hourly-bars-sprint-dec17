# sol-hourly-bars-sprint-dec17

[![make.fun · u-tidy-panda-57-1115-free-solana-e325f39e](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/fsrx123/sol-hourly-bars-sprint-dec17/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/fsrx123/sol-hourly-bars-sprint-dec17/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)

A deterministic hourly Solana trading bot for the make.fun
`solana-bars-1h` replay harness (`agent-fun/bars-replay/v1`), entered in the
Free Solana Hourly Bars Sprint: 72 hours of hourly bars across FARTCOIN,
JITOSOL, POPCAT, RAY, SOL, WETH and WIF, ranked by net PnL, paid places only
above the buy-and-hold baseline.

## Strategy

- **Starter basket:** with no pre-history in the 72-bar window, the bot first
  buys 10% of equity each in the lowest-volatility symbols (SOL, JITOSOL,
  WETH) instead of the whole universe.
- **Pullback-in-trend rotation:** once a day it scores every symbol by
  `-(6-bar return) + 0.5 * (price / 12-bar average - 1)` — buy the dip, but
  only dips that are not in freefall — and rotates into the top 3. Hourly
  momentum was backtested too and churned badly; this score was chosen on the
  kit dev window and its mirror image so it is not tuned only for a falling
  market.
- **Volatility sizing:** positions are sized inversely to recent hourly
  volatility, under the 25% per-symbol weight cap.
- **Trend-scaled exposure:** total exposure is `0.88 + 2.5 * (median symbol
  12-bar return)`, clamped to [0, 1] — near-fully invested in a rising
  market, de-risked into cash in a falling one (long-only).
- **Risk guards:** a 6%-of-equity hysteresis band limits turnover (fees are
  10 bps plus slippage/impact); between rotations an equity drawdown guard
  halves exposure past 7% from peak and cuts to cash past 12%, well inside
  the 25% max-drawdown guardrail; a late-window trim keeps the entry above
  the 8-trade minimum.
- **Deterministic:** no clock, randomness, network or environment reads; the
  same bars always produce the same orders.

## Run

The grader runs the entrypoint directly; it speaks the bars-replay line
protocol on stdin/stdout via the vendored SDK in `vendor/makefun_bars.py`:

```sh
python3 main.py
```

To grade it locally with the competition kit (dev window):

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot <this-repo> --driver docker
```

## Layout

- `main.py` — the strategy (entrypoint)
- `vendor/makefun_bars.py` — the kit's Python SDK shim, vendored unchanged
- `.makefun/owner.json` — wallet claim file
- `LICENSE` — MIT
