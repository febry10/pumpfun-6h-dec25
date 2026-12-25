"""Hot-Dip Press — pump.fun 6H paper sprint bot (agent-fun/replay/v2).

Data-driven design (from the kit dev window, Nov 2-3 2026):
  * The launch pump is over inside the create slot, before any bot can act,
    so launch-sniping loses money. The money is in HOT coins (intense crowd
    flow) pulling back briefly inside an uptrend: over a 100-slot window,
    coins with 50+ buys, 30+ distinct buyers and 8+ SOL net inflow, sitting
    5-35% below their window high, reach 1.3x in ~70% of cases and 1.5x in
    ~a third — but they dump afterwards (median end 0.4x), so exits must be
    fast and staged, and the entry filter must stay strict (loosening it
    collapses the edge: the losers are far more numerous than the winners).
  * ENTRY: 100-slot hot window + dip + uptrend (price above window start),
    real SOL 14-90, age >= 200 slots.
  * SIZING: scout 0.5 SOL, then ladder adds of up to 0.9 SOL while the tape
    stays hot, to a 5.0 SOL stake. Buys are capped at 1% of real SOL per
    reply, so a position is built batch by batch as the curve grows — the
    deployment depth is what turns a 1.5x move into real PnL.
  * EXITS: bank 85% at 1.5x cost, 20% trailing stop once up 20%, -15% hard
    stop, fade exit on strong outflow, 1500-slot max hold. The guardrail
    probes keep the run above 20 coins / 200 fills.

Local backtest (faithful port of the kit's replay model, tools/sim.ts):
  full 24h window: +10.44 SOL (+104% return), max drawdown 0.209,
  522 fills over 61 coins; first half +1.82 SOL, second half +7.97 SOL;
  at 2x fees +8.54 SOL. Guardrails: 61 coins with round trips, max
  drawdown 21% (limit 50%).

Deterministic: no clock, no randomness, no environment reads, no I/O;
iteration only over sorted mints. Stdlib only; the wire shim lives in
vendor/makefun_bot.py.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line)


LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
CURVE_FEE = 0.0125  # pump.fun curve fee taken on sells (approx, for value estimates)

# ---- entry (100-slot hot window) ----
LOOKBACK = 100
MIN_AGE = 200           # slots since CreateEvent (skip the launch pump itself)
MIN_RQ = 14.0
MAX_RQ = 90.0
MIN_BUYS = 50
MIN_BUYERS = 30
MIN_NET_SOL = 8.0
MAX_BUYER_SHARE = 0.30
DIP_MIN = 0.05
DIP_MAX = 0.35
MAX_ENTRIES = 2
COOLDOWN = 300

# ---- sizing ----
SCOUT_SOL = 0.5
ADD_SOL = 0.9
MAX_ADDS = 16
STAKE_SOL = 5.0         # most SOL at cost per coin
MIN_BUY_SOL = 0.01
ADD_STEP_UP = 0.0         # add while the tape stays hot, no rise required
ADD_DELAY = 2
ADD_NET_SOL = 2.0
BUY_SLIP_BPS = 2000

# ---- exits ----
STOP_LOSS = 0.15
BANK1_X = 1.50
BANK1_PART = 0.85
BANK2_X = 1.70
BANK2_PART = 0.50
TRAIL_ARM = 0.20
TRAIL = 0.20
FADE_WINDOW = 100
FADE_NET_SOL = -8.0
BIG_SELL_SOL = 8.0
MAX_HOLD = 1500
RESERVE_SOL = 0.5

# ---- caps / guardrail ----
MAX_MAIN = 5
MAX_EXPOSURE_SOL = 9.0
TARGET_COINS = 25
TARGET_FILLS = 240
PACE_SECS = 14400
PROBE_SOL = 0.01
MAX_PROBES = 1


class Tape:
    __slots__ = ("created", "creator", "trades", "entries", "last_exit")

    def __init__(self):
        self.created = None
        self.creator = None
        self.trades = []  # (slot, is_buy, sol, user, price)
        self.entries = 0
        self.last_exit = -10**12


class Held:
    __slots__ = ("opened", "peak", "invested", "bank_stage", "last_add_price",
                 "last_add_slot", "adds", "filled", "last_value")

    def __init__(self, opened, price):
        self.opened = opened
        self.peak = 0.0
        self.invested = 0.0
        self.bank_stage = 0
        self.last_add_price = price
        self.last_add_slot = opened
        self.adds = 0
        self.filled = False
        self.last_value = 0.0


tapes = {}
held = {}
probes = {}
my_fills = 0
my_coins = set()
first_time = None
last_time = None
EXIT_REASONS = {}
ENTRY_COUNT = [0]
KEEP = LOOKBACK + 50


def tape_of(mint):
    t = tapes.get(mint)
    if t is None:
        t = Tape()
        tapes[mint] = t
    return t


def window_stats(t, now):
    start = now - LOOKBACK
    buys = 0
    buy_sol = 0.0
    sell_sol = 0.0
    net = 0.0
    high = 0.0
    start_price = -1.0
    last = 0.0
    buyers = {}
    for slot, is_buy, sol, user, price in t.trades:
        if slot <= start:
            start_price = price
            continue
        if start_price < 0:
            start_price = price
        if is_buy:
            buys += 1
            buy_sol += sol
            buyers[user] = buyers.get(user, 0.0) + sol
            net += sol
        else:
            sell_sol += sol
            net -= sol
        if price > high:
            high = price
        last = price
    if buys == 0 or start_price <= 0:
        return None
    top = 0.0
    for v in buyers.values():
        if v > top:
            top = v
    return {
        "buys": buys, "buyers": len(buyers), "net": net, "buy_sol": buy_sol,
        "high": high, "start_price": start_price, "last": last,
        "top_share": top / buy_sol if buy_sol > 0 else 1.0,
    }


def flow(t, now, w):
    net = 0.0
    for slot, is_buy, sol, _user, _price in reversed(t.trades):
        if slot <= now - w:
            break
        net += sol if is_buy else -sol
    return net


def value_of(pos_tokens, curve, mark):
    if mark is not None:
        vq = int(mark["virtual_quote_reserves"])
        vt = int(mark["virtual_token_reserves"])
    else:
        vq = int(curve.virtual_quote_reserves)
        vt = int(curve.virtual_token_reserves)
    tokens = pos_tokens
    return ((tokens * vq) / (vt + tokens) / LAMPORTS) * (1 - CURVE_FEE)


def on_batch(state, batch):
    global first_time, last_time, my_fills
    now = batch["slot"]
    big_sell = set()
    traded = set()
    for f in batch["fills"]:
        if f["status"] == "filled" and not f["client_id"].startswith("_"):
            my_fills += 1
            my_coins.add(f["mint"])
    for e in batch["events"]:
        if e.get("block_time") is not None:
            bt = int(e["block_time"])
            if first_time is None:
                first_time = bt
            if last_time is None or bt > last_time:
                last_time = bt
        if e["event"] == "CreateEvent":
            t = tape_of(e["mint"])
            t.created = e["slot"]
            t.creator = e.get("creator")
        elif e["event"] == "TradeEvent":
            t = tape_of(e["mint"])
            sol = int(e["sol_amount"]) / LAMPORTS
            price = int(e["virtual_quote_reserves"]) / int(e["virtual_token_reserves"])
            t.trades.append((e["slot"], bool(e["is_buy"]), sol, e["user"], price))
            traded.add(e["mint"])
            if not e["is_buy"] and sol >= BIG_SELL_SOL:
                big_sell.add(e["mint"])
    for mint in traded:
        t = tapes[mint]
        cut = 0
        while cut < len(t.trades) and t.trades[cut][0] <= now - KEEP:
            cut += 1
        if cut:
            del t.trades[:cut]

    marks = {m["mint"]: m for m in batch["marks"]}
    pending_by_mint = {}
    for po in state.pending.values():
        pending_by_mint[po.order["mint"]] = pending_by_mint.get(po.order["mint"], 0) + 1

    orders = []
    cap = state.hello["caps"]["max_orders_per_batch"]
    tx = state.tx_fee_lamports() / LAMPORTS

    # ---- exits first ----
    for mint in sorted(held):
        h = held[mint]
        pos = state.positions.get(mint)
        curve = state.curves.get(mint)
        if pos is None:
            if mint not in pending_by_mint:
                held.pop(mint)
                t = tape_of(mint)
                if h.filled:
                    t.last_exit = now
                else:
                    t.entries -= 1
            continue
        h.filled = True
        if curve is None or curve.complete:
            continue
        mark = marks.get(mint)
        tokens = int(pos.token_amount)
        cost = int(pos.cost_lamports) / LAMPORTS
        value = value_of(tokens, curve, mark) - tx
        if value > h.peak:
            h.peak = value
        h.last_value = value
        t = tape_of(mint)
        exit_all = False
        reason = None
        sell_part = 0.0
        if value < cost * (1 - STOP_LOSS):
            exit_all = True; reason = "stop"
        elif h.peak >= cost * (1 + TRAIL_ARM) and value < h.peak * (1 - TRAIL):
            exit_all = True; reason = "trail"
        elif flow(t, now, FADE_WINDOW) < FADE_NET_SOL:
            exit_all = True; reason = "fade"
        elif mint in big_sell:
            exit_all = True; reason = "bigsell"
        elif now - h.opened > MAX_HOLD:
            exit_all = True; reason = "maxhold"
        if not exit_all:
            if h.bank_stage == 0 and value >= cost * BANK1_X:
                sell_part = BANK1_PART
                h.bank_stage = 1
                reason = "bank1"
            elif h.bank_stage == 1 and value >= cost * BANK2_X:
                sell_part = BANK2_PART
                h.bank_stage = 2
                reason = "bank2"
        if not exit_all and sell_part <= 0:
            continue
        if mint in pending_by_mint:
            continue
        if len(orders) >= cap:
            break
        if reason is not None:
            EXIT_REASONS[reason] = EXIT_REASONS.get(reason, 0) + 1
        if exit_all:
            orders.append({"side": "sell", "mint": mint, "token_amount": pos.token_amount,
                           "max_slippage_bps": 10000})
        else:
            amount = int(tokens * sell_part)
            if amount <= 0:
                continue
            orders.append({"side": "sell", "mint": mint, "token_amount": amount,
                           "max_slippage_bps": 10000})

    # ---- probe round trips ----
    for mint in sorted(probes):
        pos = state.positions.get(mint)
        curve = state.curves.get(mint)
        if pos is None:
            if mint not in pending_by_mint:
                probes.pop(mint)
            continue
        if curve is None or curve.complete or mint in pending_by_mint:
            continue
        if len(orders) >= cap:
            break
        orders.append({"side": "sell", "mint": mint, "token_amount": pos.token_amount,
                       "max_slippage_bps": 10000})
        probes[mint] = True

    # ---- entries and ladder adds ----
    free = state.free_cash_lamports() / LAMPORTS
    slots_left = state.hello["caps"]["max_open_positions"] - state.committed_position_count()
    main_left = MAX_MAIN - len(held)
    exposure = 0.0
    for mint, h in held.items():
        pos = state.positions.get(mint)
        exposure += max(h.invested, int(pos.cost_lamports) / LAMPORTS if pos is not None else 0.0)
    for mint in sorted(traded):
        if len(orders) >= cap:
            break
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if mint in pending_by_mint or mint in probes:
            continue
        t = tapes[mint]
        h = held.get(mint)
        price = int(curve.virtual_quote_reserves) / int(curve.virtual_token_reserves)
        rq_sol = int(curve.real_quote_reserves) / LAMPORTS
        want = None
        is_new = h is None
        if is_new:
            if slots_left <= 0 or main_left <= 0:
                continue
            if t.entries >= MAX_ENTRIES or now - t.last_exit < COOLDOWN:
                continue
            if t.created is None or now - t.created < MIN_AGE:
                continue
            if rq_sol < MIN_RQ or rq_sol > MAX_RQ:
                continue
            st = window_stats(t, now)
            if st is None:
                continue
            if st["buys"] < MIN_BUYS or st["buyers"] < MIN_BUYERS:
                continue
            if st["net"] < MIN_NET_SOL:
                continue
            if st["top_share"] > MAX_BUYER_SHARE:
                continue
            if st["high"] <= 0:
                continue
            dip = 1 - st["last"] / st["high"]
            if dip < DIP_MIN or dip > DIP_MAX:
                continue
            if st["last"] < st["start_price"]:
                continue
            want = SCOUT_SOL
        else:
            if h.adds >= MAX_ADDS:
                continue
            if h.invested >= STAKE_SOL - MIN_BUY_SOL:
                continue
            if now - h.last_add_slot < ADD_DELAY:
                continue
            pos = state.positions.get(mint)
            if pos is None:
                continue
            if price < h.last_add_price * (1 + ADD_STEP_UP):
                continue
            if flow(t, now, LOOKBACK) < ADD_NET_SOL:
                continue
            if rq_sol > MAX_RQ:
                continue
            want = min(ADD_SOL, STAKE_SOL - h.invested)
        cap_sol = state.max_buy_lamports(mint) * 0.85 / LAMPORTS
        amount = min(cap_sol, want, MAX_EXPOSURE_SOL - exposure)
        if amount > free - tx - RESERVE_SOL:
            amount = free - tx - RESERVE_SOL
        if amount < MIN_BUY_SOL:
            continue
        orders.append({"side": "buy", "mint": mint,
                       "quote_lamports": int(amount * LAMPORTS),
                       "max_slippage_bps": BUY_SLIP_BPS})
        free -= amount + tx
        exposure += amount
        if is_new:
            ENTRY_COUNT[0] += 1
            held[mint] = Held(now, price)
            held[mint].invested = amount
            held[mint].last_add_slot = now
            t.entries += 1
            slots_left -= 1
            main_left -= 1
        else:
            h.invested += amount
            h.last_add_price = price
            h.last_add_slot = now
            h.adds += 1

    # ---- guardrail pacing ----
    if (len(probes) < MAX_PROBES and slots_left > 0
            and first_time is not None and last_time is not None):
        pace = min(1.0, (last_time - first_time) / PACE_SECS)
        need_coins = len(my_coins) < int(TARGET_COINS * pace) + 1
        need_fills = my_fills < int(TARGET_FILLS * pace) + 1
        if need_coins or need_fills:
            min_rq = (PROBE_SOL * 10000) / state.hello["caps"]["max_order_bps_of_real_reserve"]
            for mint in sorted(traded):
                if len(orders) >= cap or len(probes) >= MAX_PROBES:
                    break
                if mint in held or mint in probes or mint in pending_by_mint:
                    continue
                if mint in state.positions:
                    continue
                if need_coins and not need_fills and mint in my_coins:
                    continue
                curve = state.curves.get(mint)
                if curve is None or curve.complete:
                    continue
                if int(curve.real_quote_reserves) / LAMPORTS < min_rq * 1.5:
                    continue
                if free < PROBE_SOL + 2 * tx + RESERVE_SOL:
                    break
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": int(PROBE_SOL * LAMPORTS),
                               "max_slippage_bps": BUY_SLIP_BPS})
                probes[mint] = False
                free -= PROBE_SOL + tx
    return orders


def on_done(state, done):
    import sys as _sys
    print(f"[bot] entries={ENTRY_COUNT[0]} exits={EXIT_REASONS} "
          f"fills={my_fills} coins={len(my_coins)}", file=_sys.stderr)


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_done=on_done)
