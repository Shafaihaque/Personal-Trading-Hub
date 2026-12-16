"""
The 1m and 5m charts used to ask for "bars since midnight UTC today". In the
evening (ET), on weekends and before the open there are none, so the default
dashboard view was an empty chart. They now return the latest New York trading
session instead.

Runs only when TEST_DATABASE_URL points at a scratch Postgres database.
"""

import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

os.environ.setdefault("SECRET_KEY", "test-secret")

import pytest

from app.models1.models import Candle1m, Candle5m, Candle1d
from app.routers.stocks.candles import get_candles

PG_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="TEST_DATABASE_URL not set")

SYM = "SESSTEST"
TABLES = (Candle1m, Candle5m, Candle1d)


@pytest.fixture
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    engine = create_engine(PG_URL)
    for t in TABLES:
        t.__table__.create(engine, checkfirst=True)
    s = sessionmaker(bind=engine)()

    def clean():
        for t in TABLES:
            s.query(t).filter(t.symbol == SYM).delete()
        s.commit()

    clean()
    yield s
    clean()
    s.close()
    engine.dispose()


def utc(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc)


def add(db, table, ts, price=100):
    p = Decimal(str(price))
    db.add(table(symbol=SYM, bucket_start=ts, open=p, high=p, low=p, close=p, volume=1))


def minutes(start, n, step=1):
    return [start + timedelta(minutes=i * step) for i in range(n)]


def stamps(rows):
    return [datetime.fromtimestamp(r["ts"] / 1000, tz=timezone.utc) for r in rows]


def call(db, tf="1m", limit=300, since=None):
    return get_candles(SYM, tickInterval=tf, limit=limit, since=since, db=db)


def test_returns_last_session_when_market_is_closed(db):
    # Thu Dec 10 and Fri Dec 11 2026 sessions (9:30 ET = 14:30 UTC in winter)
    thu = minutes(utc(2026, 12, 10, 14, 30), 30)
    fri = minutes(utc(2026, 12, 11, 14, 30), 30)
    for ts in thu + fri:
        add(db, Candle1m, ts)
    db.commit()

    got = stamps(call(db))
    assert got == fri  # Friday only, oldest first, Thursday excluded


def test_evening_bars_stay_in_their_new_york_day(db):
    # 20:30 ET on Fri Dec 11 is 01:30 UTC on Sat Dec 12. The old UTC-midnight
    # cut-off put it on a different "day" from the rest of the session.
    day = minutes(utc(2026, 12, 11, 14, 30), 10)
    late = [utc(2026, 12, 12, 1, 30)]
    prev = minutes(utc(2026, 12, 10, 20, 0), 5)
    for ts in day + late + prev:
        add(db, Candle1m, ts)
    db.commit()

    assert stamps(call(db)) == day + late


def test_summer_time_session(db):
    # In July 9:30 ET is 13:30 UTC; the day boundary moves with daylight saving
    jul = minutes(utc(2026, 7, 2, 13, 30), 20, step=5)
    prev = minutes(utc(2026, 7, 1, 19, 0), 5, step=5)
    for ts in jul + prev:
        add(db, Candle5m, ts)
    db.commit()

    assert stamps(call(db, tf="5m")) == jul


def test_limit_keeps_the_latest_bars(db):
    bars = minutes(utc(2026, 12, 11, 14, 30), 390)
    for ts in bars:
        add(db, Candle1m, ts)
    db.commit()

    assert stamps(call(db, limit=100)) == bars[-100:]


def test_no_bars_returns_empty_list(db):
    assert call(db) == []


def test_since_parameter_still_wins(db):
    thu = minutes(utc(2026, 12, 10, 15, 0), 3)
    fri = minutes(utc(2026, 12, 11, 15, 0), 3)
    for ts in thu + fri:
        add(db, Candle1m, ts)
    db.commit()

    assert stamps(call(db, since=date(2026, 12, 10))) == thu + fri


def test_daily_bars_unchanged(db):
    days = [utc(2026, 12, d, 5) for d in (7, 8, 9, 10, 11)]
    for ts in days:
        add(db, Candle1d, ts)
    db.commit()

    assert stamps(call(db, tf="1d")) == days
