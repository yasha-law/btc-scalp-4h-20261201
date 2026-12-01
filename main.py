import json
import sys


FAST = 5
SLOW = 48
PULLBACK = 0.005
ATR_FLOOR = 0.00008
RISK_FRACTION = 0.20


class Strategy:
    def __init__(self):
        self.prices = []
        self.fast_ema = None
        self.slow_ema = None
        self.atr = 0.0
        self.position = False
        self.entry = 0.0
        self.entry_atr = 0.0
        self.age = 0
        self.pending = None
        self.client = 0

    def on_batch(self, state, batch):
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled" and self.pending:
                self.position = self.pending == "buy"
                if self.position:
                    self.entry = int(fill["price"]) / 100000
                    self.entry_atr = max(self.atr, self.entry * ATR_FLOOR)
                    self.age = 0
                self.pending = None

        bars = batch["bars"]
        if not bars:
            return []
        bar = bars[0]
        close = int(bar["c"]) / 100000
        high = int(bar["h"]) / 100000
        low = int(bar["l"]) / 100000
        previous = self.prices[-1] if self.prices else close
        true_range = max(high - low, abs(high - previous), abs(low - previous))
        self.atr = true_range if not self.atr else (self.atr * 13 + true_range) / 14
        self.prices.append(close)
        if len(self.prices) > SLOW * 3:
            self.prices.pop(0)
        fast_alpha = 2.0 / (FAST + 1)
        slow_alpha = 2.0 / (SLOW + 1)
        self.fast_ema = close if self.fast_ema is None else self.fast_ema + fast_alpha * (close - self.fast_ema)
        self.slow_ema = close if self.slow_ema is None else self.slow_ema + slow_alpha * (close - self.slow_ema)

        if self.pending:
            return []
        held = state.positions.get("CBBTC")
        if self.position and held:
            self.age += 1
            if close <= self.entry - 6.0 * self.entry_atr or close >= self.entry + 10.0 * self.entry_atr or self.age >= 1440:
                self.pending = "sell"
                self.client += 1
                return [{"side": "sell", "symbol": "CBBTC", "qty": str(held.qty),
                         "max_slippage_bps": 10000, "client_id": "exit-%d" % self.client}]
            return []
        if len(self.prices) < SLOW or held:
            return []
        fast = self.fast_ema
        slow = self.slow_ema
        atr_pct = self.atr / close if close else 0.0
        pullback = (fast - close) / fast if fast else 0.0
        if fast > slow and atr_pct >= ATR_FLOOR and 0.0 <= pullback <= PULLBACK and state.depth_at("CBBTC"):
            size = min(state.cash * RISK_FRACTION, state.equity * RISK_FRACTION)
            size = min(size, max(0, state.cash - 1))
            if size >= 100000000:
                self.pending = "buy"
                self.client += 1
                return [{"side": "buy", "symbol": "CBBTC", "notional_quote_units": str(int(size)),
                         "max_slippage_bps": 10000, "client_id": "entry-%d" % self.client}]
        return []


class Holding:
    __slots__ = ("qty",)

    def __init__(self, qty):
        self.qty = qty


class State:
    def __init__(self, hello):
        self.hello = hello
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}
        self.latest = {}

    def apply(self, batch):
        for bar in batch["bars"]:
            self.latest[bar["symbol"]] = bar
        self.cash = int(batch["account"]["cash_quote_units"])
        self.equity = int(batch["account"]["equity_quote_units"])
        self.positions = {p["symbol"]: Holding(int(p["qty"])) for p in batch["account"]["positions"]}

    def depth_at(self, symbol):
        bar = self.latest.get(symbol)
        return None if bar is None else [int(depth) for depth in bar["c_depth"]]


def main():
    strategy = Strategy()
    state = None
    for line in sys.stdin:
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            state = State(message)
        elif kind == "batch":
            state.apply(message)
            reply = {"type": "reply", "seq": message["seq"], "orders": strategy.on_batch(state, message)}
            print(json.dumps(reply, separators=(",", ":")), flush=True)
        elif kind == "done":
            break
        else:
            raise ValueError("unknown protocol message")


if __name__ == "__main__":
    main()
