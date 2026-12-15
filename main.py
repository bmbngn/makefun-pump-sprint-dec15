"""Pump.fun 6h paper-sprint bot: established-coin dip-bounce + guardrail sleeve.

Design notes (from replaying earlier house dev windows, kept honest):
  * Momentum is a trap on this tape.  Strong recent inflow, a high buy
    imbalance and a fast price run-up all predicted NEGATIVE forward
    returns in the dev data (imbalance above ~0.8 averaged about -19% log
    over the next 1500 slots), and a momentum bot lost several SOL.
    This bot therefore never chases strength: it only buys weakness in
    coins that have already proved they can attract a crowd.
  * Main sleeve ("dip-bounce"): a coin must be established (old enough,
    many trades, many distinct buyers, real SOL still in the curve), must
    have fallen a long way from its own peak (a real dip, not a wiggle,
    and not a total collapse either), the creator must not be dumping
    into the dip, no single holder may dominate the float, and the tape
    must still be alive (recent trades on both sides, no mania-level buy
    imbalance).  Entries are sized by the harness size cap, exits are a
    fixed take-profit / stop-loss / time stop plus a trailing stop once
    the bounce has paid something.
  * Guardrail sleeve: the competition only ranks an entry that round-trips
    at least 0.01 SOL on at least 20 distinct coins with drawdown under
    50%.  In a 6-hour final window the dip-bounce filter alone can fire
    too rarely to clear 20 coins, so a second, much smaller sleeve buys
    tiny clips of other established, liquid, non-mania coins on a steady
    pace and exits them on the same risk rules.  Its job is breadth, not
    profit; clips stay near the 0.01 SOL counting minimum so a bad sleeve
    coin cannot hurt.
  * One entry per mint, ever.  Re-entering a mint that already stopped us
    out was the single most expensive mistake in earlier replays: a coin
    that failed once is information, not a second chance.  Every mint we
    buy (either sleeve) is blacklisted for the rest of the run.
  * Honest profile: on dev replays this family of rules makes a slightly
    negative median 6-hour slice with a fat right tail.  Parameters are
    chosen for the least-bad median plus tail, never for the maximum dev
    score, which is almost surely overfit to that window's coins.

Paper money only.  No network, no secrets, no clock, no randomness: the
same event stream always produces the same orders.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- strategy parameters (slots are ~0.4s; 9000 slots ~= 1 hour) ----------
PARAMS = {
    # main dip-bounce sleeve
    "main_min_age": 3500,          # established: not a fresh launch
    "main_min_trades": 40,
    "main_min_buyers": 18,
    "main_min_real_sol": 6.0,      # SOL still in the curve
    "dip_min": 0.35,               # at least 35% below its own peak ...
    "dip_max": 0.70,               # ... but not more than 70% (dead coin)
    "peak_min_mult": 1.8,          # peak price vs launch price: it ran once
    "top_holder_max": 0.45,        # share of float held by the largest holder
    "creator_sell_window": 1500,   # creator dumping inside this window vetoes
    "activity_window": 600,        # tape must be alive inside this window
    "activity_min_trades": 3,
    "imbalance_max": 0.80,         # buy share of recent flow: mania veto
    "bounce_min": 0.05,             # price must be this far above its recent low
    "bounce_window": 1500,
    "main_stake_sol": 0.45,        # target clip, still bounded by size cap
    "main_min_stake_sol": 0.05,
    "main_max_positions": 2,
    "tp": 0.30,                    # take profit +38%
    "sl": -0.15,                   # stop loss -24%
    "trail_arm": 0.10,             # trailing stop arms after +18% ...
    "trail_gap": 0.08,             # ... and exits 14% below the post-entry peak
    "main_timeout": 6000,          # ~50 minutes, then flatten whatever is left
    # guardrail sleeve
    "sleeve_stake_sol": 0.013,     # just above the 0.01 SOL counting minimum
    "sleeve_min_age": 600,
    "sleeve_min_trades": 12,
    "sleeve_min_buyers": 6,
    "sleeve_min_real_sol": 1.5,
    "sleeve_dip_min": 0.05,        # mild weakness preferred, not strength
    "sleeve_dip_max": 0.90,
    "sleeve_tp": 0.15,
    "sleeve_sl": -0.12,
    "sleeve_timeout": 1500,        # fast turnover feeds the count
    "sleeve_max_positions": 3,
    "count_target": 28,            # counted mints we pace toward (bar is 20)
    "pace_slots": 100000,           # assumed 6h window in slots for pacing
    # shared
    "slippage_bps": 2500,
    "min_cash_reserve_sol": 0.25,
}


class Coin:
    """Everything the bot remembers about one mint."""

    __slots__ = (
        "mint", "created_slot", "creator", "launch_price", "peak_price",
        "peak_slot", "last_price", "last_slot", "trades", "buyers",
        "holders", "float_tokens", "creator_net", "creator_last_sell",
        "flow", "prices", "complete",
    )

    def __init__(self, mint, slot, creator):
        self.mint = mint
        self.created_slot = slot
        self.creator = creator
        self.launch_price = 0.0
        self.peak_price = 0.0
        self.peak_slot = slot
        self.last_price = 0.0
        self.last_slot = slot
        self.trades = 0
        self.buyers = set()
        self.holders = {}
        self.float_tokens = 0
        self.creator_net = 0
        self.creator_last_sell = -10**9
        self.flow = deque()        # (slot, buy_lamports, sell_lamports)
        self.prices = deque()      # (slot, price) for bounce confirmation
        self.complete = False


class Position:
    """One open (or pending) position of ours."""

    __slots__ = ("mint", "sleeve", "entry_slot", "entry_price", "peak_price",
                 "stake", "sell_sent", "filled")

    def __init__(self, mint, sleeve, slot, price, stake):
        self.mint = mint
        self.sleeve = sleeve
        self.entry_slot = slot
        self.entry_price = price
        self.peak_price = price
        self.stake = stake
        self.sell_sent = False
        self.filled = False


def _price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


class Bot:
    def __init__(self, params=None):
        self.p = dict(PARAMS)
        if params:
            self.p.update(params)
        self.coins = {}
        self.positions = {}        # mint -> Position (ours, incl. pending)
        self.ever_bought = set()   # one entry per mint, ever
        self.counted = set()       # mints with a >=0.01 SOL buy fill
        self.first_slot = None
        self.last_prune = 0
        self.active = {}           # mint -> last trade slot (entry scan set)

    # -- tape tracking ------------------------------------------------------
    def _coin(self, mint, slot, creator=None):
        coin = self.coins.get(mint)
        if coin is None:
            coin = Coin(mint, slot, creator)
            self.coins[mint] = coin
        if creator and not coin.creator:
            coin.creator = creator
        return coin

    def _observe(self, batch):
        for e in batch["events"]:
            kind = e["event"]
            mint = e["mint"]
            slot = e["slot"]
            if kind == "CreateEvent":
                coin = self._coin(mint, slot, e.get("creator"))
                coin.created_slot = slot
                vq = int(e["virtual_quote_reserves"])
                vt = int(e["virtual_token_reserves"])
                if vt > 0:
                    coin.launch_price = vq / vt
                    coin.peak_price = max(coin.peak_price, coin.launch_price)
                    coin.last_price = coin.launch_price
                continue
            coin = self._coin(mint, slot, e.get("creator"))
            if kind == "CompleteEvent":
                coin.complete = True
                continue
            # TradeEvent
            coin.trades += 1
            coin.last_slot = slot
            self.active[mint] = slot
            vq = int(e["virtual_quote_reserves"])
            vt = int(e["virtual_token_reserves"])
            if vt > 0:
                price = vq / vt
                coin.last_price = price
                if price > coin.peak_price:
                    coin.peak_price = price
                    coin.peak_slot = slot
                if coin.launch_price <= 0:
                    coin.launch_price = price
                coin.prices.append((slot, price))
                while coin.prices and coin.prices[0][0] < slot - 4000:
                    coin.prices.popleft()
            user = e["user"]
            tokens = int(e["token_amount"])
            quote = int(e.get("quote_amount") or e.get("sol_amount") or 0)
            if e["is_buy"]:
                coin.buyers.add(user)
                coin.holders[user] = coin.holders.get(user, 0) + tokens
                coin.float_tokens += tokens
                coin.flow.append((slot, quote, 0))
                if user == coin.creator:
                    coin.creator_net += tokens
            else:
                coin.holders[user] = coin.holders.get(user, 0) - tokens
                coin.float_tokens -= tokens
                coin.flow.append((slot, 0, quote))
                if user == coin.creator:
                    coin.creator_net -= tokens
                    coin.creator_last_sell = slot
            while coin.flow and coin.flow[0][0] < slot - 3000:
                coin.flow.popleft()

    def _observe_fills(self, batch):
        for f in batch["fills"]:
            mint = f["mint"]
            pos = self.positions.get(mint)
            if f["side"] == "buy":
                if f["status"] == "filled":
                    if int(f["quote_lamports"]) >= SOL // 100:
                        self.counted.add(mint)
                    if pos is not None:
                        pos.filled = True
                        pos.entry_slot = f["slot"]
                        tokens = int(f["token_amount"])
                        if tokens > 0:
                            pos.entry_price = int(f["quote_lamports"]) / tokens
                            pos.peak_price = max(pos.peak_price, pos.entry_price)
                elif pos is not None and not pos.filled:
                    # rejected/failed buy: free the slot, mint stays blacklisted
                    del self.positions[mint]
            else:  # sell
                if f["status"] == "filled":
                    if pos is not None:
                        del self.positions[mint]
                elif pos is not None:
                    pos.sell_sent = False  # retry on a later batch

    def _prune(self, slot):
        if slot - self.last_prune < 5000:
            return
        self.last_prune = slot
        dead = [m for m, c in self.coins.items()
                if m not in self.positions and slot - c.last_slot > 30000]
        for m in dead:
            del self.coins[m]

    # -- signal helpers -----------------------------------------------------
    def _recent_flow(self, coin, slot, window):
        buys = sells = trades = 0
        for s, b, x in coin.flow:
            if s >= slot - window:
                buys += b
                sells += x
                trades += 1
        return buys, sells, trades

    def _top_holder_share(self, coin):
        if coin.float_tokens <= 0 or not coin.holders:
            return 1.0
        top = max(coin.holders.values())
        return top / coin.float_tokens if top > 0 else 0.0

    def _dip(self, coin):
        if coin.peak_price <= 0 or coin.last_price <= 0:
            return 0.0
        return 1.0 - coin.last_price / coin.peak_price

    def _established(self, coin, curve, slot, sleeve):
        p = self.p
        if coin.complete or curve is None or curve.complete:
            return False
        if coin.mint in self.ever_bought or coin.mint in self.positions:
            return False
        age = slot - coin.created_slot
        if sleeve:
            if age < p["sleeve_min_age"] or coin.trades < p["sleeve_min_trades"]:
                return False
            if len(coin.buyers) < p["sleeve_min_buyers"]:
                return False
            if curve.real_quote_reserves < p["sleeve_min_real_sol"] * SOL:
                return False
            dip = self._dip(coin)
            if not (p["sleeve_dip_min"] <= dip <= p["sleeve_dip_max"]):
                return False
        else:
            if age < p["main_min_age"] or coin.trades < p["main_min_trades"]:
                return False
            if len(coin.buyers) < p["main_min_buyers"]:
                return False
            if curve.real_quote_reserves < p["main_min_real_sol"] * SOL:
                return False
            dip = self._dip(coin)
            if not (p["dip_min"] <= dip <= p["dip_max"]):
                return False
            if coin.launch_price > 0 and coin.peak_price < p["peak_min_mult"] * coin.launch_price:
                return False
            if self._top_holder_share(coin) > p["top_holder_max"]:
                return False
            if p["bounce_min"] > 0:
                low = min((pr for s, pr in coin.prices
                           if s >= slot - p["bounce_window"]), default=0.0)
                if low <= 0 or coin.last_price < low * (1.0 + p["bounce_min"]):
                    return False
        # creator must not be dumping into us, in either sleeve
        if slot - coin.creator_last_sell < p["creator_sell_window"]:
            return False
        # tape alive, but not mania: recent buy imbalance predicted losses
        buys, sells, trades = self._recent_flow(coin, slot, p["activity_window"])
        if trades < p["activity_min_trades"]:
            return False
        total = buys + sells
        if total > 0 and buys / total > p["imbalance_max"]:
            return False
        return True

    def _score(self, coin, curve, slot):
        """Rank candidates: deeper established dip, more crowd, more depth."""
        dip = self._dip(coin)
        crowd = min(len(coin.buyers), 120) / 120.0
        depth = min(curve.real_quote_reserves / (40.0 * SOL), 1.0)
        age = min((slot - coin.created_slot) / 20000.0, 1.0)
        return 2.0 * dip + crowd + depth + 0.5 * age

    # -- exits --------------------------------------------------------------
    def _exit_orders(self, state, slot):
        p = self.p
        orders = []
        for mint, pos in list(self.positions.items()):
            holding = state.positions.get(mint)
            if holding is None or holding.token_amount <= 0 or pos.sell_sent:
                continue
            curve = state.curves.get(mint)
            price = _price(curve)
            if price <= 0:
                continue
            if price > pos.peak_price:
                pos.peak_price = price
            entry = pos.entry_price if pos.entry_price > 0 else price
            ret = price / entry - 1.0
            held = slot - pos.entry_slot
            if pos.sleeve:
                reason = (ret >= p["sleeve_tp"] or ret <= p["sleeve_sl"]
                          or held >= p["sleeve_timeout"])
            else:
                trail = (pos.peak_price >= entry * (1.0 + p["trail_arm"])
                         and price <= pos.peak_price * (1.0 - p["trail_gap"]))
                reason = (ret >= p["tp"] or ret <= p["sl"] or trail
                          or held >= p["main_timeout"])
            coin = self.coins.get(mint)
            if coin is not None and slot - coin.creator_last_sell < 200 and ret < 0.05:
                reason = True  # creator started dumping on us: leave
            if curve is not None and curve.complete:
                reason = True
            if reason:
                orders.append({
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": p["slippage_bps"],
                })
                pos.sell_sent = True
        return orders

    # -- entries ------------------------------------------------------------
    def _sleeve_due(self, slot):
        """Pace the guardrail sleeve so 20+ counted mints land inside 6h.

        The bot cannot see the window length, so it paces against an
        assumed 6-hour window from the first batch: if counted mints lag
        the linear pace toward the target, the sleeve is due.  Early on
        (first ~30 minutes) it always works, banking breadth while the
        dip filter is still waiting for coins to establish.
        """
        if len(self.counted) >= self.p["count_target"]:
            return False
        if self.first_slot is None:
            return True
        elapsed = slot - self.first_slot
        pace = self.p["count_target"] * elapsed / self.p["pace_slots"]
        return len(self.counted) + len(self.positions) < pace + 2.0

    def _entry_orders(self, state, slot, budget):
        p = self.p
        if budget <= 0:
            return []
        caps = state.hello["caps"]
        free = state.free_cash_lamports()
        reserve = int(p["min_cash_reserve_sol"] * SOL)
        open_main = sum(1 for q in self.positions.values() if not q.sleeve)
        open_sleeve = sum(1 for q in self.positions.values() if q.sleeve)
        committed = state.committed_position_count()
        orders = []

        def try_buy(sleeve, stake_sol, min_stake_sol):
            nonlocal free, committed, open_main, open_sleeve
            if len(orders) >= budget:
                return
            if committed >= caps["max_open_positions"]:
                return
            if sleeve and open_sleeve >= p["sleeve_max_positions"]:
                return
            if not sleeve and open_main >= p["main_max_positions"]:
                return
            best = None
            # only coins with a live tape can pass the activity gate anyway
            for mint, last in list(self.active.items()):
                if slot - last > p["activity_window"]:
                    del self.active[mint]
                    continue
                coin = self.coins.get(mint)
                if coin is None:
                    continue
                curve = state.curves.get(mint)
                if not self._established(coin, curve, slot, sleeve):
                    continue
                cap = state.max_buy_lamports(mint)
                stake = min(int(stake_sol * SOL), int(cap * 0.95))
                if stake < int(min_stake_sol * SOL):
                    continue
                score = self._score(coin, curve, slot)
                if best is None or score > best[0] or (score == best[0] and mint < best[1]):
                    best = (score, mint, stake)
            if best is None:
                return
            _, mint, stake = best
            if free - stake < reserve:
                return
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": stake,
                "max_slippage_bps": p["slippage_bps"],
            })
            coin = self.coins[mint]
            self.positions[mint] = Position(mint, sleeve, slot, coin.last_price, stake)
            self.ever_bought.add(mint)
            free -= stake + state.tx_fee_lamports()
            committed += 1
            if sleeve:
                open_sleeve += 1
            else:
                open_main += 1

        # main dip-bounce first: it is the profit engine
        while len(orders) < budget:
            before = len(orders)
            try_buy(False, p["main_stake_sol"], p["main_min_stake_sol"])
            if len(orders) == before:
                break
        # then the guardrail sleeve, only while pacing says we need breadth
        if self._sleeve_due(slot):
            while len(orders) < budget:
                before = len(orders)
                try_buy(True, p["sleeve_stake_sol"], 0.011)
                if len(orders) == before:
                    break
        return orders

    # -- protocol entry point ----------------------------------------------
    def on_batch(self, state, batch):
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        self._observe_fills(batch)
        self._observe(batch)
        self._prune(slot)
        cap = state.hello["caps"]["max_orders_per_batch"]
        orders = self._exit_orders(state, slot)
        if len(orders) < cap:
            orders += self._entry_orders(state, slot, cap - len(orders))
        return orders[:cap]


_BOT = Bot()


def on_batch(state, batch):
    return _BOT.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
