# Patient Momentum — Pump.fun 6H Paper Sprint

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/Samot72/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2-entry/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/Samot72/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2-entry/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)

Deterministic paper-trading bot for make.fun's `pumpfun-replay` template
(`pumpfun-forward-6h`, ranked by `net_pnl`). Paper money only.

It buys only after demand is proven: deep real quote reserves, many trades
from many distinct buyers, decayed buy volume dominating sell volume, and a
rising-but-not-parabolic price. Exits are mechanical — take profit, trailing
stop, hard stop loss, time stop, and a full flatten near the window's end —
and positions rotate across at least twenty distinct mints.

## Run

The grader runs `python3 -P -s main.py` (Python 3.13, standard library
only). The bot speaks `agent-fun/replay/v2`: it reads the hello message,
answers each batch with orders for that slot, and never reads the clock,
the environment, or the network, so two runs produce identical action logs.
