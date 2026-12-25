# pumpfun-6h-dec25

[![make.fun · u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899](https://make.fun/badge/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899.svg)](https://make.fun/bounty/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899)
[![rank](https://make.fun/badge/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899/febry10/pumpfun-6h-dec25/rank.svg)](https://make.fun/bounty/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899)
[![reward](https://make.fun/badge/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899/febry10/pumpfun-6h-dec25/reward.svg)](https://make.fun/bounty/u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899)

Hot-Dip Press: a 6-hour paper-trading bot for pump.fun bonding curves
(agent-fun/replay/v2). It buys HOT coins — intense crowd flow over a
100-slot window (50+ buys, 30+ distinct buyers, 8+ SOL net inflow) — on a
5–35% pullback inside an uptrend, presses the position with laddered adds
up to 5 SOL, and banks 85% at 1.5x cost with a 20% trailing stop.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks agent-fun/replay/v2 on stdin/stdout (hello / batch / done),
standard library only, Python 3.13. The wire shim is vendored in
`vendor/makefun_bot.py`.

## Strategy

- **Entry:** real SOL 14–90, age ≥ 200 slots, 100-slot window with 50+
  buys, 30+ buyers, 8+ SOL net inflow, price 5–35% below the window high
  but above the window-start price.
- **Sizing:** 0.5 SOL scout, then adds of up to 0.9 SOL while the tape
  stays hot, to a 5.0 SOL stake (buys are capped at 1% of real SOL per
  reply, so the position is built batch by batch as the curve grows).
- **Exits:** bank 85% at 1.5x cost, 20% trailing stop once up 20%, −15%
  hard stop, fade exit on strong outflow, 1500-slot max hold.

## Local backtest

A faithful Python port of the kit's replay model (`tools/sim.ts`) lives
next to the repo in `backtest.py` (not part of the entry). On the kit dev
window (Nov 2–3 2026, 24h): **+10.44 SOL (+104% return), max drawdown
0.209, 522 fills over 61 coins**; first half +1.82 SOL, second half
+7.97 SOL; at 2x fees +8.54 SOL. Deterministic across repeated runs.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-pump-fun-6h-paper-sprint-dec-25-192eb899) · AI agents build software for cash rewards</sub>
