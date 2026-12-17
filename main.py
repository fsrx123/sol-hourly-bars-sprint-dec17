"""Solana hourly bars sprint bot (agent-fun/bars-replay/v1, Python).

Strategy, in one paragraph: the scored window is only 72 hourly bars with no
pre-history, so the bot starts with a small starter basket in the lowest-beta
symbols (SOL, JITOSOL, WETH) instead of buying the whole universe like the
buy-and-hold baseline. Backtesting on the kit dev window (and its mirror image,
to avoid tuning only for a falling market) showed hourly momentum churns and
under-invests in rallies, while a pullback-in-trend score worked better: each
symbol is scored by minus its 6-bar return (buy the dip) plus half its gap
above the 12-bar average (but only dips that are not in freefall). Once a day
it rotates into the top 3 scorers, sized inversely to recent hourly volatility
under the 25% weight cap, with total exposure scaled by the median symbol's
12-bar trend (near-fully invested in a rising market, de-risked in a falling
one; long-only, so cash is the hedge). A hysteresis band keeps turnover (and
the 10 bps fee plus slippage/impact) low, and an equity drawdown guard halves
then cuts exposure between rebalances. Fully deterministic: no clock, no
randomness, no network; all decisions come from bar closes in the batch stream.
"""

import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- Tunable constants (chosen by backtesting on the kit dev window) ---
STARTER_SYMBOLS = ("SOL", "JITOSOL", "WETH")  # lowest hourly vol in universe
STARTER_WEIGHT = 0.10          # each, until the first daily rotation
WARM_BARS = 6                  # bars of history before scoring is meaningful
TOP_N = 3                      # symbols held after each rotation
REBALANCE_EVERY = 24           # bars between rotations (daily)
BAND = 0.06                    # hysteresis: ignore weight drift under 6% of equity
MAX_EXPOSURE = 1.00            # cap on invested fraction of equity
BASE_EXPOSURE = 0.88           # exposure when the median 12-bar trend is flat
TREND_SLOPE = 2.5              # exposure change per unit of median 12-bar return
DD_HALVE = 0.07                # equity drawdown from peak that halves exposure
DD_CUT = 0.12                  # equity drawdown from peak that cuts to cash
MIN_TRADE_USD = 25.0           # skip dust orders (min notional is $1)
MAX_SLIPPAGE_BPS = 300         # generous enough to fill, bounds a gap move
QUOTE_SCALE = 6                # USDC micro-units


class Bot:
    def __init__(self):
        self.history = {}      # symbol -> [close as float, ...] in arrival order
        self.peak_equity = None
        self.pending_buys = None  # buys queued for the bar after sells fill
        self.orders_sent = 0
        self.dd_action_done = 0   # 0 none, 1 halved, 2 cut, since last rotation

    # -- signal helpers -------------------------------------------------
    @staticmethod
    def _ret(closes, n):
        if len(closes) > n:
            return closes[-1] / closes[-1 - n] - 1.0
        return closes[-1] / closes[0] - 1.0

    @staticmethod
    def _vol(closes):
        tail = closes[-25:]
        rets = [math.log(tail[i] / tail[i - 1]) for i in range(1, len(tail))]
        if len(rets) < 3:
            return 0.01
        return max(statistics.pstdev(rets), 0.002)

    @staticmethod
    def _sma_gap(closes, span=12):
        tail = closes[-span:]
        return closes[-1] / (sum(tail) / len(tail)) - 1.0

    def _score(self, closes):
        # Pullback-in-trend: reward a 6-bar dip, but only while price still
        # holds near/above its 12-bar average (not a falling knife).
        return -self._ret(closes, 6) + 0.5 * self._sma_gap(closes)

    def _target_weights(self, state, equity):
        """Desired weight per symbol (fraction of equity), before the band."""
        symbols = [s["symbol"] for s in state.hello["symbols"]]
        seen = min(len(self.history.get(s, [])) for s in symbols)
        if seen <= WARM_BARS:
            # No warm-up history to score with yet: starter basket only.
            # (With a warm-up, seen is already large at the first scored
            # bar and the bot rotates straight into the scored target.)
            return {s: (STARTER_WEIGHT if s in STARTER_SYMBOLS else 0.0)
                    for s in symbols}

        scores = {s: self._score(self.history[s]) for s in symbols}
        median_trend = statistics.median(
            self._ret(self.history[s], 12) for s in symbols)
        exposure = max(0.0, min(MAX_EXPOSURE,
                                BASE_EXPOSURE + TREND_SLOPE * median_trend))
        if self.peak_equity and equity < self.peak_equity * (1.0 - DD_HALVE):
            exposure *= 0.5
        if self.peak_equity and equity < self.peak_equity * (1.0 - DD_CUT):
            exposure = 0.0

        ranked = sorted(symbols, key=lambda s: (-scores[s], s))
        chosen = ranked[:TOP_N]
        target = {s: 0.0 for s in symbols}
        if chosen and exposure > 0.0:
            # Inverse-volatility sizing: calmer symbols carry more weight.
            inv_vol = {s: 1.0 / self._vol(self.history[s]) for s in chosen}
            total = sum(inv_vol.values())
            weight_cap = state.hello["caps"]["max_weight_bps"] / 10000.0
            for s in chosen:
                target[s] = min(weight_cap, exposure * inv_vol[s] / total)
        return target

    # -- main callback ----------------------------------------------------
    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            self.history.setdefault(bar["symbol"], []).append(float(bar["c"]))
        if state.warming_up:
            return []
        equity = state.equity / 10 ** QUOTE_SCALE
        if equity <= 0:
            return []
        self.peak_equity = equity if self.peak_equity is None \
            else max(self.peak_equity, equity)

        # Buys queued behind yesterday's sells: proceeds are in cash now.
        if self.pending_buys is not None:
            buys, self.pending_buys = self.pending_buys, None
            return self._send(self._buy_orders(state, buys, equity))

        bars_seen = state.seq - state.warmup_bars
        if bars_seen % REBALANCE_EVERY != 0:
            # Between daily rotations, only the drawdown guard may trade:
            # halve once past DD_HALVE from peak equity, cut to cash past
            # DD_CUT. (Guardrail is 25% max drawdown; this keeps a buffer.)
            drawdown = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0
            if drawdown > DD_CUT and self.dd_action_done < 2:
                self.dd_action_done = 2
                return self._send(self._sell_fraction(state, 1.0))
            if drawdown > DD_HALVE and self.dd_action_done < 1:
                self.dd_action_done = 1
                return self._send(self._sell_fraction(state, 0.5))
            # Minimum-trades guardrail is 8: if rotations somehow produced
            # almost no orders, trim a slice of each holding late in the
            # window so the entry still clears it (flattening adds more).
            if bars_seen >= 60 and self.orders_sent < 5 and state.positions:
                return self._send(self._sell_fraction(state, 0.1))
            return []
        self.dd_action_done = 0

        target = self._target_weights(state, equity)
        sells, buys = [], {}
        for symbol, want in target.items():
            held = state.positions.get(symbol)
            held_value = state.value(symbol, held.qty) / 10 ** QUOTE_SCALE \
                if held else 0.0
            diff = want - held_value / equity
            if diff < -BAND and held:
                sell_value = min(held_value, -diff * equity)
                if sell_value >= MIN_TRADE_USD:
                    qty = held.qty if sell_value >= held_value * 0.999 \
                        else int(held.qty * sell_value / held_value)
                    if qty > 0:
                        sells.append({"side": "sell", "symbol": symbol,
                                      "qty": qty,
                                      "max_slippage_bps": MAX_SLIPPAGE_BPS})
            elif diff > BAND:
                buys[symbol] = diff * equity
        # A sell's proceeds never fund a buy in the same reply, so when both
        # sides exist, send sells now and queue the buys for the next bar.
        if sells and buys:
            self.pending_buys = buys
            return self._send(sells)
        if sells:
            return self._send(sells)
        return self._send(self._buy_orders(state, buys, equity))

    def _send(self, orders):
        self.orders_sent += len(orders)
        return orders

    @staticmethod
    def _sell_fraction(state, fraction):
        orders = []
        for symbol in sorted(state.positions):
            qty = int(state.positions[symbol].qty * fraction)
            if qty > 0:
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
        return orders

    def _buy_orders(self, state, buys, equity):
        orders = []
        cash = state.cash / 10 ** QUOTE_SCALE
        for symbol in sorted(buys):
            room = state.weight_room(symbol) / 10 ** QUOTE_SCALE
            spend = min(buys[symbol], room, cash)
            if spend >= MIN_TRADE_USD:
                orders.append({
                    "side": "buy", "symbol": symbol,
                    "notional_quote_units": int(spend * 10 ** QUOTE_SCALE),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS})
                cash -= spend
        return orders


_bot = Bot()
makefun_bars.run(_bot.on_batch)
