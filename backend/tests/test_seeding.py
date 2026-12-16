"""
Seeding a symbol used to run a 30-60+ second Yahoo download inside the web
request, and added the symbol to the worker's tracked set before checking that
Yahoo had any data for it. It now runs in the worker, the API only queues it,
and only symbols with data get tracked.
"""

import os

os.environ.setdefault("SECRET_KEY", "test-secret")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.deps import get_db
from app.routers.stocks import symbols
from app.services import seeding


class FakeRedis:
    def __init__(self):
        self.kv, self.ttl, self.sets, self.published = {}, {}, {}, []

    def get(self, k):
        return self.kv.get(k)

    def set(self, k, v, ex=None, nx=False):
        if nx and k in self.kv:
            return None
        self.kv[k], self.ttl[k] = v, ex
        return True

    def delete(self, k):
        self.kv.pop(k, None)

    def sadd(self, k, *v):
        self.sets.setdefault(k, set()).update(v)

    def publish(self, ch, msg):
        self.published.append(ch)


@pytest.fixture
def api(monkeypatch):
    r = FakeRedis()
    state = {"queued": [], "history": set()}
    monkeypatch.setattr(symbols, "_redis", r)
    monkeypatch.setattr(symbols, "queue_seed", lambda s: state["queued"].append(s))
    monkeypatch.setattr(symbols, "has_history", lambda db, s: s in state["history"])
    app = FastAPI()
    app.include_router(symbols.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: None
    state["client"], state["redis"] = TestClient(app), r
    return state


# --- symbol validation ------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("aapl", "AAPL"), (" msft ", "MSFT"), ("BRK-B", "BRK-B"), ("BTC-USD", "BTC-USD"),
    ("^GSPC", "^GSPC"), ("EURUSD=X", "EURUSD=X"), ("RY.TO", "RY.TO"),
])
def test_valid_symbols(raw, expected):
    assert seeding.normalize_symbol(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "TOOLONGSYMBOL", "AA PL", "AAPL;DROP", "../x", "-AAPL"])
def test_invalid_symbols(raw):
    assert seeding.normalize_symbol(raw) is None


# --- POST /symbols/seed -----------------------------------------------------

def test_seed_queues_job_and_returns_immediately(api):
    res = api["client"].post("/api/symbols/seed?symbol=goog")
    assert res.status_code == 202
    assert res.json() == {"symbol": "GOOG", "status": "queued"}
    assert api["queued"] == ["GOOG"]
    # not tracked until the worker has loaded data
    assert "GOOG" not in api["redis"].sets.get(seeding.WATCHED_KEY, set())


def test_seed_does_not_queue_twice(api):
    c = api["client"]
    c.post("/api/symbols/seed?symbol=GOOG")
    api["redis"].kv["seed:GOOG"] = "running"
    res = c.post("/api/symbols/seed?symbol=GOOG")
    assert res.status_code == 202
    assert res.json()["status"] == "running"
    assert api["queued"] == ["GOOG"]


def test_seed_skips_symbols_that_already_have_history(api):
    api["history"].add("AAPL")
    res = api["client"].post("/api/symbols/seed?symbol=AAPL")
    assert res.status_code == 200
    assert res.json()["status"] == "done"
    assert api["queued"] == []
    assert "AAPL" in api["redis"].sets[seeding.WATCHED_KEY]


def test_seed_can_retry_after_failure(api):
    api["redis"].kv["seed:ZZZ"] = "failed"
    res = api["client"].post("/api/symbols/seed?symbol=ZZZ")
    assert res.json()["status"] == "queued"
    assert api["queued"] == ["ZZZ"]


def test_seed_rejects_invalid_symbol(api):
    assert api["client"].post("/api/symbols/seed?symbol=not%20a%20symbol").status_code == 422
    assert api["queued"] == []


def test_seed_returns_503_and_clears_status_when_queue_is_down(api, monkeypatch):
    def broken(sym):
        raise ConnectionError("broker down")
    monkeypatch.setattr(symbols, "queue_seed", broken)
    res = api["client"].post("/api/symbols/seed?symbol=GOOG")
    assert res.status_code == 503
    assert "seed:GOOG" not in api["redis"].kv  # so a retry can queue it


# --- GET /symbols/seed/status -----------------------------------------------

def test_status(api):
    c = api["client"]
    assert c.get("/api/symbols/seed/status?symbol=GOOG").json()["status"] == "none"
    c.post("/api/symbols/seed?symbol=GOOG")
    assert c.get("/api/symbols/seed/status?symbol=goog").json() == {"symbol": "GOOG", "status": "queued"}
    api["history"].add("MSFT")
    assert c.get("/api/symbols/seed/status?symbol=MSFT").json()["status"] == "done"


# --- the worker job -----------------------------------------------------------

class FakeDB:
    def __init__(self):
        self.rollbacks = 0

    def rollback(self):
        self.rollbacks += 1


def test_run_seed_tracks_symbol_only_after_success(monkeypatch):
    r = FakeRedis()
    seen = []

    def fake_backfill(db, r_, sym):
        seen.append(r_.get("seed:GOOG"))  # status while running
        return {"1m": 390, "5m": 78, "1h": 400, "1d": 1250}

    monkeypatch.setattr(seeding, "backfill_symbol", fake_backfill)
    assert seeding.run_seed(FakeDB(), r, "GOOG") == "done"
    assert seen == ["running"]
    assert r.sets[seeding.WATCHED_KEY] == {"GOOG"}
    assert r.kv["seed:GOOG"] == "done" and r.ttl["seed:GOOG"] == seeding.FINAL_TTL


def test_run_seed_with_no_data_does_not_track(monkeypatch):
    r = FakeRedis()
    monkeypatch.setattr(seeding, "backfill_symbol", lambda db, r_, s: {"1m": 0, "5m": 0, "1h": 0, "1d": 0})
    assert seeding.run_seed(FakeDB(), r, "ZZZZQ") == "failed"
    assert seeding.WATCHED_KEY not in r.sets
    assert r.kv["seed:ZZZZQ"] == "failed"


def test_run_seed_error_marks_failed(monkeypatch):
    r, db = FakeRedis(), FakeDB()

    def boom(*a):
        raise RuntimeError("Yahoo down")

    monkeypatch.setattr(seeding, "backfill_symbol", boom)
    assert seeding.run_seed(db, r, "GOOG") == "failed"
    assert db.rollbacks == 1
    assert seeding.WATCHED_KEY not in r.sets
