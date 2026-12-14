"""Patient Momentum — deterministic pump.fun paper-trading bot (agent-fun/replay/v2).

The hello message gives the caps and fees; each batch carries events for one
slot and expects orders back. This bot only buys a coin after the market has
already proved demand, because round-trip fees (~1.25% a leg plus the tx fee)
make the break-even move on a thin mint larger than most signals:

* real quote reserves deep enough that the 1%-of-reserve order cap still
  allows a meaningful ticket;
* many trades from many distinct buyers, with recent buy volume dominating
  recent sell volume (decayed by slot distance);
* price rising over the recent trade window, but not already parabolic from
  creation and not rolling over from its peak.

Exits are mechanical: take profit, a trailing stop once a position has run,
a hard stop loss, a time stop for positions that go nowhere, and a full
flatten near the end of the window. Positions rotate so the run touches at
least twenty distinct mints (the guardrail), relaxing entry filters late in
the window if the count is behind. Everything is a pure function of the
hello/batch stream: no clock, no randomness, no network.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# Entry filters.
MIN_REAL_QUOTE = 8 * SOL          # cap (1% of reserve) then allows >= 0.08 SOL
MIN_TRADES = 25
MIN_BUYERS = 12
MIN_FLOW_RATIO = 2.2              # decayed buy volume / decayed sell volume
MIN_RECENT_GAIN = 0.15            # price vs ~30 trades ago
MAX_GAIN_FROM_CREATE = 2.5        # skip already-parabolic coins
MAX_OFF_PEAK = 0.10               # skip coins rolling over
TICKET = 6 * SOL // 100           # 0.06 SOL per position
MIN_TICKET = 2 * SOL // 100       # never bother below 0.02 SOL
BUY_SLIPPAGE_BPS = 800
SELL_SLIPPAGE_BPS = 1500

# Exit rules.
TAKE_PROFIT = 0.35
TRAIL_ARM = 0.20                  # peak gain that arms the trailing stop
TRAIL_DROP = 0.12                 # fall from peak price that triggers it
STOP_LOSS = -0.16
TIME_STOP_SLOTS = 6000            # ~40 minutes at 0.4s slots
WINDOW_SLOTS = 54000              # 6 hours
FLATTEN_AT = 51500                # slots after start: sell everything
TARGET_MINTS = 22                 # guardrail is 20 distinct mints


class Coin:
    __slots__ = ("created_slot", "trades", "buyers", "buy_flow", "sell_flow",
                 "flow_slot", "prices", "peak_price", "create_price", "bought")

    def __init__(self, slot):
        self.created_slot = slot
        self.trades = 0
        self.buyers = set()
        self.buy_flow = 0.0
        self.sell_flow = 0.0
        self.flow_slot = slot
        self.prices = []          # (trade_index, price) checkpoints
        self.peak_price = 0.0
        self.create_price = 0.0
        self.bought = False


coins = {}
held_since = {}                   # mint -> slot our buy was decided
peak_gain = {}                    # mint -> best gain seen while held
start_slot = None
distinct_bought = set()


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def decay(coin, slot):
    """Halve remembered flow roughly every 750 slots (~5 minutes)."""
    gap = slot - coin.flow_slot
    if gap > 0:
        factor = 0.5 ** (gap / 750.0)
        coin.buy_flow *= factor
        coin.sell_flow *= factor
        coin.flow_slot = slot


def observe(state, batch):
    slot = batch["slot"]
    for e in batch["events"]:
        mint = e["mint"]
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin(slot)
        curve = state.curves.get(mint)
        p = price_of(curve)
        if e["event"] == "CreateEvent":
            coin.created_slot = slot
            if p > 0:
                coin.create_price = p
                coin.peak_price = p
        elif e["event"] == "TradeEvent":
            coin.trades += 1
            decay(coin, slot)
            amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
            if e.get("is_buy"):
                coin.buy_flow += amount
                user = e.get("user")
                if user:
                    coin.buyers.add(user)
            else:
                coin.sell_flow += amount
            if p > 0:
                if coin.create_price == 0:
                    coin.create_price = p
                coin.peak_price = max(coin.peak_price, p)
                if coin.trades % 5 == 0:
                    coin.prices.append((coin.trades, p))
                    if len(coin.prices) > 40:
                        coin.prices.pop(0)


def recent_gain(coin, p):
    """Price change vs the checkpoint closest to 30 trades ago."""
    target = coin.trades - 30
    best = None
    for idx, old in coin.prices:
        if idx <= target:
            best = old
        else:
            break
    if not best:
        return 0.0
    return p / best - 1.0


def entry_ok(state, mint, coin, slot, relaxed):
    curve = state.curves.get(mint)
    if curve is None or curve.complete or coin.bought:
        return False
    min_quote = MIN_REAL_QUOTE // 2 if relaxed else MIN_REAL_QUOTE
    if curve.real_quote_reserves < min_quote:
        return False
    if coin.trades < (14 if relaxed else MIN_TRADES):
        return False
    if len(coin.buyers) < (7 if relaxed else MIN_BUYERS):
        return False
    decay(coin, slot)
    if coin.buy_flow < (1.6 if relaxed else MIN_FLOW_RATIO) * max(coin.sell_flow, 1.0):
        return False
    p = price_of(curve)
    if p <= 0 or coin.create_price <= 0:
        return False
    if p / coin.create_price - 1.0 > MAX_GAIN_FROM_CREATE:
        return False
    if coin.peak_price > 0 and p < coin.peak_price * (1.0 - MAX_OFF_PEAK):
        return False
    if recent_gain(coin, p) < (0.05 if relaxed else MIN_RECENT_GAIN):
        return False
    return True


def exit_orders(state, slot, elapsed):
    orders = []
    for mint, holding in list(state.positions.items()):
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        p = price_of(curve)
        value = holding.token_amount * p
        gain = value / holding.cost_lamports - 1.0 if holding.cost_lamports else 0.0
        peak_gain[mint] = max(peak_gain.get(mint, gain), gain)
        coin = coins.get(mint)
        off_peak = 0.0
        if coin is not None and coin.peak_price > 0:
            off_peak = 1.0 - p / coin.peak_price
        age = slot - held_since.get(mint, slot)
        sell = (
            elapsed >= FLATTEN_AT
            or gain >= TAKE_PROFIT
            or gain <= STOP_LOSS
            or (peak_gain[mint] >= TRAIL_ARM and off_peak >= TRAIL_DROP)
            or (age >= TIME_STOP_SLOTS and gain < 0.05)
        )
        if sell:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            held_since.pop(mint, None)
            peak_gain.pop(mint, None)
    return orders


def on_batch(state, batch):
    global start_slot
    slot = batch["slot"]
    if start_slot is None:
        start_slot = slot
    elapsed = slot - start_slot
    observe(state, batch)
    caps = state.hello["caps"]
    orders = exit_orders(state, slot, elapsed)
    if elapsed >= FLATTEN_AT:
        return orders[: caps["max_orders_per_batch"]]

    # Behind on distinct mints late in the window -> relax the filters.
    behind = len(distinct_bought) < TARGET_MINTS
    relaxed = behind and elapsed > WINDOW_SLOTS * 0.55
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    free = state.free_cash_lamports()
    tx = state.tx_fee_lamports()

    # Rank candidates by decayed buy flow, strongest demand first.
    candidates = []
    for mint, coin in coins.items():
        if mint in state.positions:
            continue
        if entry_ok(state, mint, coin, slot, relaxed):
            candidates.append((coin.buy_flow, mint))
    candidates.sort(reverse=True)

    for _, mint in candidates:
        if slots_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        amount = min(TICKET, state.max_buy_lamports(mint))
        if amount < MIN_TICKET or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        coins[mint].bought = True
        distinct_bought.add(mint)
        held_since[mint] = slot
        free -= amount + tx
        slots_free -= 1
    return orders[: caps["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
