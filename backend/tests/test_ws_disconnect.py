"""
The live-price WebSocket only noticed a closed tab when a send failed. While
the market is closed the price doesn't change, nothing is sent, and the
handler kept polling Redis every few seconds forever for every closed tab.
"""

import asyncio
import json
import os

os.environ.setdefault("SECRET_KEY", "test-secret")

import pytest

from app.routers.stocks import realtimeupdates as rt

TICK = json.dumps({"symbol": "AAPL", "price": 100.0})


class FakeRedis:
    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    async def get(self, key):
        self.calls += 1
        return self.values[min(self.calls - 1, len(self.values) - 1)]


class FakeWebSocket:
    """Client that disconnects after `close_after` seconds."""

    def __init__(self, close_after):
        self.close_after = close_after
        self.sent = []
        self.closed = False

    async def accept(self):
        pass

    async def send_text(self, text):
        if self.closed:
            raise RuntimeError("Cannot call send once a close message has been sent.")
        self.sent.append(text)

    async def receive(self):
        await asyncio.sleep(self.close_after)
        self.closed = True
        return {"type": "websocket.disconnect", "code": 1001}


@pytest.fixture
def fake_redis(monkeypatch):
    def install(values):
        r = FakeRedis(values)

        async def get_redis():
            return r

        async def initial(symbol):
            return TICK

        monkeypatch.setattr(rt, "get_redis", get_redis)
        monkeypatch.setattr(rt, "get_initial_price", initial)
        monkeypatch.setattr(rt, "POLL_INTERVAL", 0.02)
        return r
    return install


def run(coro, timeout=2):
    return asyncio.run(asyncio.wait_for(coro, timeout))


def test_handler_exits_when_closed_tab_and_price_unchanged(fake_redis):
    r = fake_redis([TICK])  # market closed: same price every poll
    ws = FakeWebSocket(close_after=0.2)

    run(rt.ws_ticks(ws, "aapl"))  # timed out (looped forever) before the fix

    calls = r.calls
    assert calls > 0
    assert ws.sent == [TICK]  # only the initial snapshot


def test_no_more_redis_polls_after_disconnect(fake_redis):
    r = fake_redis([TICK])
    ws = FakeWebSocket(close_after=0.1)

    async def scenario():
        await rt.ws_ticks(ws, "AAPL")
        after_close = r.calls
        await asyncio.sleep(0.2)  # ten poll intervals
        return after_close, r.calls

    after_close, later = run(scenario())
    assert later == after_close


def test_new_prices_are_still_pushed(fake_redis):
    new = json.dumps({"symbol": "AAPL", "price": 101.0})
    fake_redis([TICK, new])
    ws = FakeWebSocket(close_after=0.2)

    run(rt.ws_ticks(ws, "AAPL"))

    assert ws.sent == [TICK, new]


def test_redis_errors_do_not_end_the_stream(fake_redis, monkeypatch):
    r = fake_redis([TICK])
    new = json.dumps({"symbol": "AAPL", "price": 102.0})
    state = {"n": 0}

    async def flaky_get(key):
        state["n"] += 1
        if state["n"] == 1:
            raise ConnectionError("redis blip")
        return new

    monkeypatch.setattr(r, "get", flaky_get)
    ws = FakeWebSocket(close_after=0.2)

    run(rt.ws_ticks(ws, "AAPL"))

    assert ws.sent == [TICK, new]
