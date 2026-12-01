# SPDX-License-Identifier: MIT
"""Dip-scalp trend rider for the make.fun BTC scalp race (bars-replay/v1).

Idea, in one paragraph: the dev window shows 1-minute BTC bars are mostly
noise around a slow drift (1-minute log-return std ~7.5 bps, round-trip cost
~15 bps), so fast trend-chasing loses to fees while simply holding captures
the drift. This bot therefore rides the drift with a core position bought on
the first tradable bar, protects it with a wide 4% trailing stop, and spends
its spare cash on small dip-buying sleeves: after a 5-bar drop of 6 bps or
more it buys $110 of BTC and sells the sleeve back at +10 bps or after
15 bars, whichever comes first. The sleeves exist to keep the bot trading
often enough for the race's 20-trade bar; each sleeve is roughly breakeven
after fees, and the core carries the PnL. Everything is integer math on the
bar closes, no clock, no network, no randomness, fully deterministic.

Units: prices are integers at price_scale 5, quantities at qty_scale 8,
cash at quote_scale 6 (1 USDC = 1,000,000 quote units).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
QUOTE_UNIT = 1_000_000            # quote units per USDC
MIN_NOTIONAL = 100 * QUOTE_UNIT   # a buy must spend at least $100
SLICE = 110 * QUOTE_UNIT          # one dip sleeve costs $110
CORE_FRAC_NUM = 78                # core buys 78% of cash
CORE_FRAC_DEN = 100
DIP_K = 5                         # dip measured over this many bars
DIP_THRESH_BPS = 6                # buy a sleeve after a 5-bar drop of 6+ bps
TAKE_PROFIT_BPS = 10              # sell a sleeve at +10 bps over its fill
SLEEVE_MAX_AGE = 15               # or after 15 bars, whichever first
MAX_SLEEVES = 3                   # at most this many sleeves open at once
TRAIL_BPS = 400                   # core trailing stop: 4% below the peak close
EMA_LEN = 60                      # slow EMA used only to re-enter after a stop-out
MAX_SLIPPAGE_BPS = 100            # 1%: far above any 1-minute move in the data
MAX_SELLS_PER_BATCH = 2


class Bot:
    """All state is plain ints and lists; nothing depends on wall time."""

    def __init__(self):
        self.closes = []          # closes of CBBTC, oldest first
        self.started = False      # core bought yet
        self.out = False          # stopped out, waiting to re-enter
        self.peak = 0             # highest close since (re-)entry
        self.ema = 0              # slow EMA of closes (integer, fixed point)
        self.sleeves = []         # open sleeves: dicts qty/entry_price/age/seq
        self.next_id = 1          # deterministic client-id counter
        self.pending_sleeve = {}  # client_id -> sleeve record awaiting its fill
        self.pending_core_sell = set()  # client_ids of core sell-all orders

    def _cid(self, prefix):
        cid = "%s%d" % (prefix, self.next_id)
        self.next_id += 1
        return cid

    def _apply_fills(self, batch):
        """Fold the fills of the previous batch's orders into sleeve state."""
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                self.pending_sleeve.pop(fill.get("client_id", ""), None)
                cid = fill.get("client_id", "")
                if cid in self.pending_core_sell:
                    # Stop-out rejected: still holding, resume normal logic.
                    self.pending_core_sell.discard(cid)
                    self.out = False
                continue
            cid = fill.get("client_id", "")
            if cid in self.pending_sleeve:
                rec = self.pending_sleeve.pop(cid)
                rec["qty"] = int(fill["qty"])
                rec["entry_price"] = int(fill["price"])
                rec["age"] = 0
                if rec["qty"] > 0:
                    self.sleeves.append(rec)
            elif cid in self.pending_core_sell:
                self.pending_core_sell.discard(cid)
                self.sleeves = []
                self.out = True
            else:
                # A sleeve sell fill: drop the sleeve it closes.
                for i, sv in enumerate(self.sleeves):
                    if sv["sell_cid"] == cid:
                        del self.sleeves[i]
                        break

    def _dip_bps(self):
        """Return of the last DIP_K bars in bps (integer, truncated)."""
        if len(self.closes) <= DIP_K:
            return 0
        ref = self.closes[-1 - DIP_K]
        cur = self.closes[-1]
        return (cur - ref) * 10000 // ref

    def on_batch(self, state, batch):
        self._apply_fills(batch)

        bar = None
        for b in batch.get("bars", []):
            if b.get("symbol") == SYMBOL:
                bar = b
                break
        if bar is None:
            return []  # no new CBBTC bar this minute: decide nothing
        close = int(bar["c"])
        self.closes.append(close)
        if self.ema == 0:
            self.ema = close
        else:
            # Integer EMA, alpha 2 / (EMA_LEN + 1).
            self.ema = (2 * close + (EMA_LEN - 1) * self.ema) // (EMA_LEN + 1)
        if close > self.peak:
            self.peak = close

        if state.warming_up:
            return []

        for sv in self.sleeves:
            sv["age"] += 1

        orders = []

        # Core buy on the first tradable bar.
        if not self.started:
            notional = state.cash * CORE_FRAC_NUM // CORE_FRAC_DEN
            if notional >= MIN_NOTIONAL:
                orders.append({
                    "side": "buy", "client_id": self._cid("core"),
                    "symbol": SYMBOL, "notional_quote_units": notional,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
            self.started = True
            self.peak = close
            return orders

        # Wide trailing stop on the core: sell everything.
        if not self.out and self.peak > 0 and close * 10000 <= self.peak * (10000 - TRAIL_BPS):
            qty = 0
            holding = state.positions.get(SYMBOL)
            if holding is not None:
                qty = holding.qty
            if qty > 0:
                cid = self._cid("x")
                self.pending_core_sell.add(cid)
                orders.append({
                    "side": "sell", "client_id": cid,
                    "symbol": SYMBOL, "qty": qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
            self.sleeves = []
            self.out = True
            return orders

        # Stopped out: re-enter when the close is back above the slow EMA.
        if self.out:
            if close > self.ema:
                notional = state.cash * CORE_FRAC_NUM // CORE_FRAC_DEN
                if notional >= MIN_NOTIONAL:
                    orders.append({
                        "side": "buy", "client_id": self._cid("core"),
                        "symbol": SYMBOL, "notional_quote_units": notional,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    self.out = False
                    self.peak = close
            return orders

        # Sell sleeves that hit take-profit or their age limit.
        holding = state.positions.get(SYMBOL)
        total_qty = holding.qty if holding is not None else 0
        sold = 0
        for sv in list(self.sleeves):
            if sold >= MAX_SELLS_PER_BATCH:
                break
            due = close * 10000 >= sv["entry_price"] * (10000 + TAKE_PROFIT_BPS)
            old = sv["age"] >= SLEEVE_MAX_AGE
            if not (due or old):
                continue
            qty = min(sv["qty"], total_qty)
            if qty <= 0:
                continue
            value = state.value(SYMBOL, qty, close)
            if value < MIN_NOTIONAL and qty < total_qty:
                continue  # too small to sell alone; hold it
            cid = self._cid("s")
            sv["sell_cid"] = cid
            orders.append({
                "side": "sell", "client_id": cid,
                "symbol": SYMBOL, "qty": qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
            sold += 1
            total_qty -= qty
        if sold:
            return orders

        # Buy a new dip sleeve.
        if len(self.sleeves) < MAX_SLEEVES and self._dip_bps() <= -DIP_THRESH_BPS:
            if state.cash >= SLICE:
                cid = self._cid("b")
                self.pending_sleeve[cid] = {
                    "qty": 0, "entry_price": close, "age": 0,
                    "seq": state.seq, "sell_cid": "",
                }
                orders.append({
                    "side": "buy", "client_id": cid,
                    "symbol": SYMBOL, "notional_quote_units": SLICE,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
        return orders


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
