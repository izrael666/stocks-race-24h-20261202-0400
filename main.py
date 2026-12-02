"""Slow-momentum bot for the tokenized-stock 24h race (agent-fun/bars-replay/v1).

Idea, in one paragraph: one-minute bars of these pools are mostly noise and a
round trip costs roughly 30+ bps, so fast signals bleed fees. This bot only
looks at a four-hour horizon. Once an hour it ranks the four symbols by their
trailing 240-bar return and targets the best two, provided they are actually
up over that window; everything else targets zero. Positions are moved toward
their target in tranches (60% of the remaining gap every 20 bars), which
spreads entries and exits over time instead of betting on one minute's open,
and naturally produces enough filled orders to clear the 20-trade guardrail.
Long only, no leverage, deterministic: no clock, no randomness, no network.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

LOOKBACK = 240          # bars of trailing return used to rank symbols
REBALANCE_EVERY = 60    # bars between ranking decisions
TRANCHE_EVERY = 20      # bars between tranche orders toward a target
TOP_N = 2               # symbols held at once
TARGET_WEIGHT = 0.42    # fraction of equity per held symbol (cap is 0.50)
MIN_TRAILING = 0.002    # a symbol must be up >0.2% over the lookback to hold
GAP_TOLERANCE = 0.03    # ignore target gaps under 3% of equity (fee control)
TRANCHE_FRACTION = 0.6  # share of the remaining gap traded per tranche
MAX_SLIPPAGE_BPS = 60   # reject fills that moved far from the last close
MIN_ORDER = 2_000_000   # 2 USDC in quote units; harness minimum is 1 USDC

STOP_LOSS = 0.975       # exit a position worth under 97.5% of its cost
DIP_WEIGHT = 0.12       # equity fraction for a mean-reversion dip position
DIP_ENTRY = 0.008       # buy when 0.8% below the 240-bar mean ...
DIP_EXIT = 0.001        # ... sell when back within 0.1% of that mean
DIP_MAX_FALL = -0.02    # never dip-buy a symbol down over 2% on the lookback
DD_HALVE = 0.08         # halve all targets beyond 8% equity drawdown
DD_FLAT = 0.12          # go flat beyond 12% (guardrail allows 25%)

history = {}            # symbol -> list of closes (ints at price_scale)
targets = {}            # symbol -> target weight (fraction of equity)
core = set()            # symbols chosen by the momentum ranking
dips = set()            # symbols currently held by the dip sleeve
stopped = set()         # symbols stopped out until the next ranking
peak_equity = 0
last_tranche_seq = -10 ** 9


def trailing_return(closes, lookback):
    if len(closes) <= lookback or closes[-1 - lookback] <= 0:
        return None
    return closes[-1] / closes[-1 - lookback] - 1.0


def refresh_targets(state):
    """Rank symbols by trailing return; hold the best TOP_N that are rising."""
    scored = []
    for symbol in state.symbols:
        ret = trailing_return(history.get(symbol, []), LOOKBACK)
        if ret is not None:
            scored.append((ret, symbol))
    scored.sort(reverse=True)
    core.clear()
    core.update(symbol for ret, symbol in scored[:TOP_N] if ret > MIN_TRAILING)
    stopped.clear()
    apply_targets(state)


def apply_targets(state):
    """Combine core, dip and risk rules into per-symbol target weights."""
    global peak_equity
    peak_equity = max(peak_equity, state.equity)
    drawdown = 1.0 - state.equity / peak_equity if peak_equity else 0.0
    scale = 0.0 if drawdown > DD_FLAT else 0.5 if drawdown > DD_HALVE else 1.0
    for symbol in state.symbols:
        if symbol in stopped:
            targets[symbol] = 0.0
        elif symbol in core:
            targets[symbol] = TARGET_WEIGHT * scale
        elif symbol in dips:
            targets[symbol] = DIP_WEIGHT * scale
        else:
            targets[symbol] = 0.0


def refresh_dips_and_stops(state):
    """Update dip-sleeve membership and stop-losses between rankings."""
    for symbol in state.symbols:
        closes = history.get(symbol, [])
        held = state.positions.get(symbol)
        if held and held.cost > 0:
            if state.value(symbol, held.qty) < STOP_LOSS * held.cost:
                stopped.add(symbol)
                dips.discard(symbol)
                continue
        if len(closes) <= LOOKBACK or symbol in core or symbol in stopped:
            continue
        mean = sum(closes[-LOOKBACK:]) / LOOKBACK
        deviation = closes[-1] / mean - 1.0
        if symbol in dips:
            if deviation > -DIP_EXIT:
                dips.discard(symbol)
        elif deviation < -DIP_ENTRY:
            ret = trailing_return(closes, LOOKBACK)
            if ret is not None and ret > DIP_MAX_FALL:
                dips.add(symbol)
    apply_targets(state)


def tranche_orders(state):
    """Move each position 60% of the way to its target weight."""
    orders = []
    equity = state.equity
    if equity <= 0:
        return orders
    cash_left = state.cash
    # Sells first in the list; buys are capped by cash on hand because sell
    # proceeds from the same reply never fund its buys.
    for symbol in sorted(state.symbols):
        held = state.positions.get(symbol)
        held_value = state.value(symbol, held.qty) if held else 0
        gap = targets.get(symbol, 0.0) * equity - held_value
        if abs(gap) < GAP_TOLERANCE * equity:
            continue
        step = int(abs(gap) * TRANCHE_FRACTION)
        if gap < 0 and held:
            # Sell a quantity worth `step`, or everything if that is smaller.
            if held_value <= step or held_value - step < MIN_ORDER:
                qty = held.qty
            else:
                qty = held.qty * step // held_value
            if qty > 0:
                orders.append({
                    "side": "sell",
                    "symbol": symbol,
                    "qty": qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
        elif gap > 0:
            spend = min(step, cash_left, state.weight_room(symbol))
            if spend >= MIN_ORDER:
                orders.append({
                    "side": "buy",
                    "symbol": symbol,
                    "notional_quote_units": spend,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
                cash_left -= spend
    return orders[:16]


def on_batch(state, batch):
    global last_tranche_seq
    for bar in batch["bars"]:
        history.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    seq = state.seq
    if seq >= LOOKBACK and seq % REBALANCE_EVERY == 0:
        refresh_targets(state)
    if seq >= LOOKBACK and seq % TRANCHE_EVERY == 0:
        refresh_dips_and_stops(state)
    if targets and seq - last_tranche_seq >= TRANCHE_EVERY:
        orders = tranche_orders(state)
        if orders:
            last_tranche_seq = seq
            return orders
    return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)
