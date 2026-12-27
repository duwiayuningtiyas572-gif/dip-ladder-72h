"""High-beta dip-ladder bot for the Solana 1H bar paper sprint.

One mechanism, three gears:
1. A small opening probe in the four high-beta names, so the book has
   beta from the first bar instead of waiting for a perfect signal.
2. Dip-ladder entries: only the four strongest assets by 24h relative
   return may be bought, and only after a 6h drop of at least 3%.
   A second rung is added only if price falls a further 2% below the
   average cost while still oversold. Cash is the default position.
3. Fast, mechanical exits: harvest half at +2%, the rest at +4%,
   stop at -3% from average cost, and a 9-bar time stop so a dip
   that does not bounce is not carried for the whole 72h window.
4. A trend sleeve for the opposite regime: when the median asset is
   up more than 6% since the window opened, the dip exits would
   surrender the move, so the three strongest names are scaled to
   24% of equity each (the per-name cap is 25%) and held under a
   5% trailing stop instead. The gate is deliberately hard to trip:
   a bounce inside a downtrend does not qualify.

Deterministic: no clock, no randomness, sorted symbol order everywhere.
Orders decided on one hourly bar fill at the next bar's open.
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

HIGH_BETA = ["FARTCOIN", "POPCAT", "RAY", "WIF"]
PROBE_FRAC = 0.01        # opening probe per high-beta name, 4% in total
DIP_FRAC = 0.08          # first dip rung, fraction of equity
MAX_POSITIONS = 4        # concentration: never more than four names
DIP_TRIGGER = -0.03      # 6h return at or below this counts as a dip
ADD_TRIGGER = -0.02      # add a rung 2% below average cost, still oversold
TAKE_HALF = 0.02         # harvest half at +2% over average cost
TAKE_REST = 0.04         # exit the rest at +4%
STOP = -0.03             # hard stop at -3% from average cost
TIME_STOP = 9            # bars before an unbounced dip is sold
COOLDOWN = 6             # bars before a stopped name may be bought again
MAX_SLIPPAGE_BPS = 400   # tolerance for the next-open fill, not a cost
SLEEVE_GATE = 0.06       # median since-open gain that proves a trend
SLEEVE_FRAC = 0.24       # per-name weight in the sleeve (cap is 25%)
SLEEVE_TRAIL = 0.05      # trailing stop under the sleeve peak gain


class DipLadder:
    def __init__(self):
        self.history = {}      # symbol -> [close, ...] in arrival order
        self.entry_bar = {}    # symbol -> bar index of first fill seen
        self.harvested = {}    # symbol -> True after the half harvest
        self.adds = {}         # symbol -> ladder rungs added
        self.cooldown_until = {}
        self.last_order_bar = {}
        self.bar = -1          # tradable bars seen so far
        self.probed = False
        self.sleeve = set()    # names currently held by the trend sleeve
        self.peak_gain = {}    # symbol -> best gain over average cost seen
        self.peak_median = 0.0  # best median since-open gain seen at a check

    def _record(self, state, batch):
        for bar in batch["bars"]:
            self.history.setdefault(bar["symbol"], []).append(int(bar["c"]))

    def _ret(self, symbol, bars):
        hist = self.history.get(symbol, [])
        if len(hist) <= bars or hist[-1 - bars] == 0:
            return None
        return hist[-1] / hist[-1 - bars] - 1.0

    def _strongest(self, state):
        """Four strongest symbols by 24h return (shorter if history is)."""
        scored = []
        for symbol in sorted(state.symbols):
            ret = self._ret(symbol, 24)
            if ret is None:
                hist = self.history.get(symbol, [])
                ret = hist[-1] / hist[0] - 1.0 if len(hist) > 1 else 0.0
            scored.append((ret, symbol))
        scored.sort(reverse=True)
        return [symbol for _, symbol in scored[:MAX_POSITIONS]]

    def _buy(self, state, symbol, frac):
        notional = int(state.equity * frac)
        notional = min(notional, state.weight_room(symbol), int(state.cash * 0.98))
        if notional < 20_000_000:  # below $20 the fill is not worth a trade
            return None
        if state.impact_bps(symbol, notional) is not None and state.impact_bps(symbol, notional) > 60:
            notional //= 2
        self.last_order_bar[symbol] = self.bar
        return {
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _sell(self, state, symbol, frac):
        holding = state.positions.get(symbol)
        if holding is None or holding.qty <= 0:
            return None
        qty = holding.qty if frac >= 1.0 else max(1, int(holding.qty * frac))
        self.last_order_bar[symbol] = self.bar
        return {
            "side": "sell",
            "symbol": symbol,
            "qty": qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def on_batch(self, state, batch):
        self._record(state, batch)
        if state.warming_up:
            return []
        self.bar += 1
        orders = []
        sold = set()

        # Sync bookkeeping with the fills the harness reports.
        for symbol in list(self.entry_bar):
            if symbol not in state.positions and self.last_order_bar.get(symbol, -9) < self.bar - 1:
                del self.entry_bar[symbol]
                self.harvested.pop(symbol, None)
                self.adds.pop(symbol, None)
        for symbol in state.positions:
            self.entry_bar.setdefault(symbol, self.bar)

        # Exits first: stop, time stop, then the two harvest levels.
        for symbol in sorted(state.positions):
            holding = state.positions[symbol]
            if holding.cost <= 0:
                continue
            gain = state.value(symbol, holding.qty) / holding.cost - 1.0
            self.peak_gain[symbol] = max(self.peak_gain.get(symbol, gain), gain)
            age = self.bar - self.entry_bar.get(symbol, self.bar)
            if symbol in self.sleeve:
                # Sleeve names ignore the dip harvest and time stop;
                # only the trailing stop (or the hard stop) ends them.
                if gain <= STOP or gain <= self.peak_gain[symbol] - SLEEVE_TRAIL:
                    order = self._sell(state, symbol, 1.0)
                    if order:
                        orders.append(order)
                        sold.add(symbol)
                        self.sleeve.discard(symbol)
                        self.cooldown_until[symbol] = self.bar + COOLDOWN
                continue
            if gain <= STOP or age >= TIME_STOP:
                order = self._sell(state, symbol, 1.0)
                if order:
                    orders.append(order)
                    sold.add(symbol)
                    self.cooldown_until[symbol] = self.bar + COOLDOWN
            elif not self.harvested.get(symbol) and gain >= TAKE_HALF:
                order = self._sell(state, symbol, 0.5)
                if order:
                    orders.append(order)
                    self.harvested[symbol] = True
            elif self.harvested.get(symbol) and gain >= TAKE_REST:
                order = self._sell(state, symbol, 1.0)
                if order:
                    orders.append(order)
                    sold.add(symbol)
                    self.cooldown_until[symbol] = self.bar + 3

        # Opening probe: beta from bar one, sized so a bad first day
        # costs little. Skipped when warm-up history already exists,
        # because then the dip rules below can judge immediately.
        if not self.probed:
            self.probed = True
            if max((len(h) for h in self.history.values()), default=0) < 7:
                for symbol in HIGH_BETA:
                    if symbol in state.symbols:
                        order = self._buy(state, symbol, PROBE_FRAC)
                        if order:
                            orders.append(order)
                return orders

        # Trend sleeve check every six bars: a proven uptrend scales
        # the three strongest names to the weight cap; anything less
        # leaves the dip ladder in charge.
        if self.bar >= 6 and self.bar % 6 == 0:
            since_open = []
            for symbol in sorted(state.symbols):
                hist = self.history.get(symbol, [])
                if len(hist) > 6:
                    since_open.append(hist[-1] / hist[0] - 1.0)
            median_gain = statistics.median(since_open) if since_open else 0.0
            recent = [self._ret(s, 6) for s in sorted(state.symbols)]
            recent = [r for r in recent if r is not None]
            median_recent = statistics.median(recent) if recent else 0.0
            # The since-open gain must also be near its own peak: a
            # window still up 3% but falling from +9% is a reversal,
            # not a trend, and re-buying it every check is how a
            # sleeve bleeds. Cooldowns from trailing exits bind here
            # exactly as they bind dip entries.
            near_peak = median_gain >= self.peak_median - 0.01
            self.peak_median = max(self.peak_median, median_gain)
            if median_gain > SLEEVE_GATE and median_recent > -0.01 and near_peak:
                self.sleeve = set(self._strongest(state)[:3])
                for symbol in sorted(self.sleeve):
                    if symbol in sold or self.cooldown_until.get(symbol, -9) > self.bar:
                        continue
                    held_value = 0
                    if symbol in state.positions:
                        held_value = state.value(symbol, state.positions[symbol].qty)
                    want = SLEEVE_FRAC - held_value / state.equity if state.equity else 0.0
                    if want > 0.02:
                        order = self._buy(state, symbol, want)
                        if order:
                            orders.append(order)
            else:
                self.sleeve = set()

        # Dip-ladder entries among the four strongest names only.
        if self.bar >= 6:
            held = [s for s in state.positions if s not in sold]
            for symbol in self._strongest(state):
                if symbol in sold or symbol in self.sleeve:
                    continue
                if self.cooldown_until.get(symbol, -9) > self.bar:
                    continue
                if self.last_order_bar.get(symbol, -9) >= self.bar - 1:
                    continue  # an order from last bar may not have filled yet
                dip = self._ret(symbol, 6)
                if dip is None or dip > DIP_TRIGGER:
                    continue
                if symbol not in state.positions:
                    if len(held) >= MAX_POSITIONS:
                        continue
                    order = self._buy(state, symbol, DIP_FRAC)
                    if order:
                        orders.append(order)
                        held.append(symbol)
                elif self.adds.get(symbol, 0) < 2:
                    holding = state.positions[symbol]
                    gain = state.value(symbol, holding.qty) / holding.cost - 1.0
                    if gain <= ADD_TRIGGER:
                        order = self._buy(state, symbol, DIP_FRAC)
                        if order:
                            orders.append(order)
                            self.adds[symbol] = self.adds.get(symbol, 0) + 1
        return orders


def main():
    bot = DipLadder()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
