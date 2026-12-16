"""
Yahoo sometimes returns the current day's bar with NaN prices. Such a bar
used to be stored, and then:
  - the backtest's final equity and CAGR became NaN -> JSON null -> the
    frontend crashed to a blank page;
  - it could never be repaired by later upserts (Postgres sorts NaN above
    every number, and the open was never overwritten).

The Postgres tests run only when TEST_DATABASE_URL points at a scratch
database, e.g.
  TEST_DATABASE_URL=postgresql+psycopg://postgres:pw@localhost:5432/test python -m pytest tests
"""

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

os.environ.setdefault("SECRET_KEY", "test-secret")

import pytest

from app.db.repository import _is_nan, upsert_candle_ohlcv
from app.models1.models import Candle1d

D = Decimal


# ---------------------------------------------------------------------------
# No database needed
# ---------------------------------------------------------------------------

class TestNanDetection:

    @pytest.mark.parametrize("v", [D("NaN"), float("nan"), None])
    def test_nan_like_values(self, v):
        assert _is_nan(v)

    @pytest.mark.parametrize("v", [D("1.5"), 0, 1.5, D("0")])
    def test_real_values(self, v):
        assert not _is_nan(v)

    def test_upsert_skips_nan_bar_without_touching_db(self):
        # db=None would raise if the function tried to use it
        assert upsert_candle_ohlcv(
            None, Candle1d, "AAPL", datetime(2026, 12, 15, tzinfo=timezone.utc),
            D("1"), D("NaN"), D("1"), D("1"), 100,
        ) is False


# ---------------------------------------------------------------------------
# Postgres
# ---------------------------------------------------------------------------

PG_URL = os.getenv("TEST_DATABASE_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="TEST_DATABASE_URL not set")

SYM = "NANTEST"
DAY0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def pg():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    engine = create_engine(PG_URL)
    Candle1d.__table__.create(engine, checkfirst=True)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.query(Candle1d).filter(Candle1d.symbol == SYM).delete()
    db.commit()
    yield db
    db.query(Candle1d).filter(Candle1d.symbol == SYM).delete()
    db.commit()
    db.close()
    engine.dispose()


def _insert_raw(db, day, o, h, l, c):
    """Insert directly, bypassing the NaN guard, to recreate a poisoned row."""
    db.add(Candle1d(symbol=SYM, bucket_start=DAY0 + timedelta(days=day),
                    open=o, high=h, low=l, close=c, volume=1))
    db.commit()


def _row(db, day):
    db.expire_all()
    return db.query(Candle1d).filter(
        Candle1d.symbol == SYM, Candle1d.bucket_start == DAY0 + timedelta(days=day)
    ).one()


@needs_pg
class TestUpsertPostgres:

    def test_nan_bar_is_not_inserted(self, pg):
        assert upsert_candle_ohlcv(pg, Candle1d, SYM, DAY0, D("NaN"), D("NaN"), D("NaN"), D("NaN"), 0) is False
        assert pg.query(Candle1d).filter(Candle1d.symbol == SYM).count() == 0

    def test_existing_nan_row_is_repaired(self, pg):
        _insert_raw(pg, 0, D("NaN"), D("NaN"), D("NaN"), D("NaN"))
        assert upsert_candle_ohlcv(pg, Candle1d, SYM, DAY0, D("10"), D("12"), D("9"), D("11"), 500)
        r = _row(pg, 0)
        assert (r.open, r.high, r.low, r.close, r.volume) == (D("10"), D("12"), D("9"), D("11"), 500)

    def test_normal_merge_still_keeps_open_and_widens_range(self, pg):
        upsert_candle_ohlcv(pg, Candle1d, SYM, DAY0, D("10"), D("12"), D("9"), D("11"), 500)
        upsert_candle_ohlcv(pg, Candle1d, SYM, DAY0, D("99"), D("13"), D("9.5"), D("12.5"), 700)
        r = _row(pg, 0)
        assert r.open == D("10")          # first open kept
        assert r.high == D("13")          # widened
        assert r.low == D("9")            # not narrowed
        assert r.close == D("12.5")
        assert r.volume == 700


@needs_pg
class TestReadPathsIgnoreNan:

    @pytest.fixture
    def client(self, pg):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from sqlalchemy.orm import sessionmaker
        from app.deps import get_db
        from app.routers.stocks.backtest import router as backtest_router
        from app.routers.stocks.stats import router as stats_router

        Session = sessionmaker(bind=pg.get_bind())

        def override():
            db = Session()
            try:
                yield db
            finally:
                db.close()

        app = FastAPI()
        app.include_router(backtest_router, prefix="/api")
        app.include_router(stats_router, prefix="/api")
        app.dependency_overrides[get_db] = override
        return TestClient(app)

    def _seed_with_nan_last_bar(self, pg, start):
        for i in range(120):
            p = D(100 + (i % 20) - (10 if (i // 20) % 2 else 0))
            pg.add(Candle1d(symbol=SYM, bucket_start=start + timedelta(days=i),
                            open=p, high=p + 1, low=p - 1, close=p, volume=1))
        pg.add(Candle1d(symbol=SYM, bucket_start=start + timedelta(days=120),
                        open=D("NaN"), high=D("NaN"), low=D("NaN"), close=D("NaN"), volume=0))
        pg.commit()

    def test_backtest_with_nan_last_bar_returns_numbers(self, client, pg):
        self._seed_with_nan_last_bar(pg, DAY0)
        res = client.post("/api/backtest", json={
            "symbol": SYM, "start": "2026-01-01", "end": "2026-12-31", "timeframe": "1d",
            "initial_cash": 10000, "strategy": {"kind": "sma_crossover", "fast": 3, "slow": 10},
        })
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["metrics"]["cagr"] is not None
        assert body["metrics"]["max_drawdown"] is not None
        assert all(p["equity"] is not None for p in body["equity_curve"])
        assert len(body["equity_curve"]) == 120   # the NaN bar was skipped

    def test_backtest_with_only_nan_bars_is_404(self, client, pg):
        _insert_raw(pg, 0, D("NaN"), D("NaN"), D("NaN"), D("NaN"))
        res = client.post("/api/backtest", json={
            "symbol": SYM, "start": "2026-01-01", "end": "2026-01-31", "timeframe": "1d",
            "initial_cash": 10000, "strategy": {"kind": "sma_crossover", "fast": 3, "slow": 10},
        })
        assert res.status_code == 404

    def test_52_week_stats_ignore_nan_bar(self, client, pg, monkeypatch):
        import app.routers.stocks.stats as stats

        class NoYahoo:
            """Ticker whose fast_info has nothing; the DB part must still work."""
            def __init__(self, *_):
                self.fast_info = object()
        monkeypatch.setattr(stats.yfinance, "Ticker", NoYahoo)

        start = datetime.now(timezone.utc) - timedelta(days=130)
        self._seed_with_nan_last_bar(pg, start)
        prices = [100 + (i % 20) - (10 if (i // 20) % 2 else 0) for i in range(120)]
        body = client.get(f"/api/stats/{SYM}").json()
        assert body.get("fifty_two_week_high") == max(prices) + 1, body
        assert body.get("fifty_two_week_low") == min(prices) - 1, body
