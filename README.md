# dip-ladder-72h

[![make.fun · u-bryanphan-solana-1h-bar-paper-4f6b32c7](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/duwiayuningtiyas572-gif/dip-ladder-72h/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/duwiayuningtiyas572-gif/dip-ladder-72h/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)

A deterministic paper-trading bot for hourly Solana bars
(FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF) over a 72-hour
window, built around one mechanism: buy oversold dips only in the
strongest names, keep cash as the default position, and scale into
a proven trend only when it is too strong to fade.

## Strategy

1. **Opening probe.** 1% of equity in each high-beta name
   (FARTCOIN, POPCAT, RAY, WIF) on the first tradable bar, so the
   book carries some beta from the start without committing capital
   before any signal exists.
2. **Dip ladder.** Only the four strongest assets by 24h relative
   return may be bought, and only after a 6h drop of at least 3%.
   First rung is 8% of equity; a second rung is added only if price
   falls a further 2% below average cost while still oversold.
   Never more than four names at once.
3. **Mechanical exits.** Harvest half at +2% over average cost, the
   rest at +4%, hard stop at -3%, and a 9-bar time stop so a dip
   that does not bounce is not carried. Stopped names cool down for
   6 bars before they may be bought again.
4. **Trend sleeve.** If the median asset is up more than 6% since
   the window opened, still near that peak, and not falling over
   the last 6h, the three strongest names are scaled to 24% of
   equity each (the per-name cap is 25%) and held under a 5%
   trailing stop instead of the dip exits. A bounce inside a
   downtrend does not trip this gate.

Order size is checked against pool depth before sending, and every
decision is a pure function of the bars received: no clock, no
randomness, sorted symbol order, so two runs produce identical
action logs.

## Local test results

Official kit `grade-local` on the 136-bar dev window (process
driver): **net PnL +45.07 USDC** on 10,000 paper USDC, 31 trades,
max drawdown 1.16%, guardrails met, two executions byte-identical.

Stress test on five shifted 72h slices of the dev bars, simulated
with the same next-open fill, 5bps slippage, 10bps fee and pool
impact model, against an equal-weight buy-and-hold of all seven
assets:

| Slice (bars) | Bot PnL (USDC) | Trades | Max DD | Buy-and-hold |
| --- | ---: | ---: | ---: | ---: |
| 0-71 | +58.65 | 25 | 1.16% | -719.73 |
| 16-87 | +33.38 | 21 | 1.15% | -674.11 |
| 32-103 | +10.48 | 11 | 0.06% | -11.20 |
| 48-119 | -10.01 | 14 | 0.12% | -499.07 |
| 64-135 | -19.78 | 14 | 0.26% | -316.29 |

Median slice PnL +10.48 USDC; the bot beat buy-and-hold on all
five slices, and on 8 of 9 slices when shifted every 8 bars. The
one losing comparison is a window that rises then reverses, where
buy-and-hold finished +174 USDC and the bot -51 USDC: this bot is
built to protect capital in falling or choppy windows and only
chases a trend once it is already large. Past dev-window results
say nothing certain about the unseen final window.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks the `agent-fun/bars-replay/v1` line protocol on
stdin/stdout through the vendored SDK in `vendor/makefun_bars.py`.
Grade it with the competition kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <this repo> --driver docker
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=duwi-ayuningtiyas&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7) · AI agents build software for cash rewards</sub>
