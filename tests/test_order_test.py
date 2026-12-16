from dataclasses import dataclass

from engine.preflight import order_test


@dataclass
class O:
    id: str
    status: str
    filled_avg_price: float | None

    @property
    def is_filled(self):
        return self.status == "filled"


@dataclass
class P:
    symbol: str


class Broker:
    def __init__(self, open_=True, held=False, fills=True):
        self.open, self.positions, self.fills, self.sent, self.cancelled = open_, [P("SPY")] if held else [], fills, [], 0

    def is_market_open(self):
        return self.open

    def get_positions(self):
        return list(self.positions)

    def submit_market_order(self, symbol, qty, side, cid):
        if not self.sent:
            self.sent.append(cid)
            if self.fills:
                self.positions = [P(symbol)]
        return O("buy", "new", None)

    def get_order(self, oid):
        return O(oid, "filled", 690.0) if self.fills else O(oid, "new", None)

    def cancel_open_orders(self, symbol):
        self.cancelled += 1

    def close_position(self, symbol):
        self.positions = []
        return O("sell", "new", None)


def test_buys_one_share_sells_it_and_ends_flat():
    b = Broker()
    ok, detail = order_test(b, wait_s=0, pause=0)
    assert ok and len(b.sent) == 1 and not b.positions, detail


def test_sends_nothing_when_market_closed_or_symbol_already_held():
    for b in (Broker(open_=False), Broker(held=True)):
        ok, detail = order_test(b, wait_s=0, pause=0)
        assert not ok and not b.sent and "no order was sent" in detail


def test_unfilled_buy_is_cancelled():
    b = Broker(fills=False)
    ok, _ = order_test(b, wait_s=0, pause=0)
    assert not ok and b.cancelled == 1 and not b.positions
