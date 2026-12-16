"""
Loading a new symbol's history from Yahoo ("seeding").

This used to run inside the web request, which held an API thread for 30-60+
seconds per symbol and stalled the whole backend when several ran at once.
It now runs in the Celery worker; the API only queues it and reports status.

Status lives in Redis under seed:<SYMBOL>: queued, running, done or failed.
"""

import json
import math
import re
from datetime import datetime, timezone
from decimal import Decimal

import yfinance

from app.db.repository import upsert_candle_ohlcv
from app.models1.models import Candle1m, Candle5m, Candle1h, Candle1d

WATCHED_KEY = "watched_symbols"
STATUS_PREFIX = "seed:"
QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"

# A queued/running status expires so a lost task (worker restarted mid-job)
# doesn't block the symbol forever; done/failed are kept for a day.
PENDING_TTL = 30 * 60
FINAL_TTL = 24 * 60 * 60

_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-=^]{0,9}$")


def normalize_symbol(raw: str) -> str | None:
    """Upper-cased symbol, or None if it can't be a ticker (e.g. 'AAPL', 'BRK-B', '^GSPC', 'BTC-USD')."""
    sym = (raw or "").strip().upper()
    if sym.startswith("^"):
        return sym if _SYMBOL_RE.match(sym[1:]) else None
    return sym if _SYMBOL_RE.match(sym) else None


def status_key(sym: str) -> str:
    return f"{STATUS_PREFIX}{sym}"


def get_status(r, sym: str) -> str | None:
    return r.get(status_key(sym))


def set_status(r, sym: str, status: str):
    ttl = PENDING_TTL if status in (QUEUED, RUNNING) else FINAL_TTL
    r.set(status_key(sym), status, ex=ttl)


def claim_queue_slot(r, sym: str) -> bool:
    """Mark the symbol queued unless a seed is already queued or running.
    Returns False if one is (so the caller doesn't queue a duplicate)."""
    if r.set(status_key(sym), QUEUED, ex=PENDING_TTL, nx=True):
        return True
    if r.get(status_key(sym)) in (DONE, FAILED):
        set_status(r, sym, QUEUED)
        return True
    return False


def has_history(db, sym: str) -> bool:
    return db.query(Candle1d.id).filter(Candle1d.symbol == sym).first() is not None


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _store(db, table, sym, df, floor, batch=100) -> int:
    """Upsert a yfinance DataFrame into a candle table, committing in batches."""
    for i, (ts_idx, row) in enumerate(df.iterrows()):
        bucket = _to_utc(floor(ts_idx.to_pydatetime()))
        vol = 0 if math.isnan(row["Volume"]) else int(row["Volume"])
        upsert_candle_ohlcv(
            db, table, sym, bucket,
            Decimal(str(row["Open"])), Decimal(str(row["High"])),
            Decimal(str(row["Low"])), Decimal(str(row["Close"])),
            vol, commit=((i + 1) % batch == 0),
        )
    db.commit()
    return len(df)


def backfill_symbol(db, r, sym: str) -> dict:
    """Download today's 1m/5m bars, 60 days of 1h and 5 years of 1d bars, and
    publish the latest price. Returns bar counts per timeframe. Errors in the
    1h and 1d downloads are logged and leave that count at 0."""
    ticker = yfinance.Ticker(sym)
    minute = lambda d: d.replace(second=0, microsecond=0)
    counts = {"1m": 0, "5m": 0, "1h": 0, "1d": 0}

    df_1m = ticker.history(period="1d", interval="1m")
    counts["1m"] = _store(db, Candle1m, sym, df_1m, minute)
    counts["5m"] = _store(db, Candle5m, sym, ticker.history(period="1d", interval="5m"), minute)

    if not df_1m.empty:
        latest = df_1m.iloc[-1]
        ts_ms = int(_to_utc(df_1m.index[-1].to_pydatetime()).timestamp() * 1000)
        payload = json.dumps({
            "symbol": sym,
            "price": float(latest["Close"]),
            "volume": 0 if math.isnan(latest["Volume"]) else int(latest["Volume"]),
            "event_ts": ts_ms,
            "newTickTimestamp": ts_ms,
        })
        try:
            r.set(f"tick:{sym}", payload)
            r.publish(f"ticks:{sym}", payload)
        except Exception as e:
            print(f"[seed] Redis error for {sym} (non-fatal): {e!r}")

    for tf, table, period, floor in (
        ("1h", Candle1h, "60d", lambda d: d.replace(minute=0, second=0, microsecond=0)),
        ("1d", Candle1d, "5y", lambda d: d.replace(hour=0, minute=0, second=0, microsecond=0)),
    ):
        try:
            counts[tf] = _store(db, table, sym, ticker.history(period=period, interval=tf), floor)
        except Exception as e:
            db.rollback()
            print(f"[seed] {tf} fetch error for {sym} (non-fatal): {e!r}")

    return counts


def run_seed(db, r, sym: str) -> str:
    """The worker job: backfill, then start tracking the symbol only if Yahoo
    actually had data for it. Returns the final status."""
    set_status(r, sym, RUNNING)
    try:
        counts = backfill_symbol(db, r, sym)
    except Exception as e:
        db.rollback()
        print(f"[seed] {sym} failed: {e!r}")
        set_status(r, sym, FAILED)
        return FAILED

    if counts["1d"] == 0 and counts["1m"] == 0:
        print(f"[seed] {sym}: Yahoo returned no data, not tracking it")
        set_status(r, sym, FAILED)
        return FAILED

    r.sadd(WATCHED_KEY, sym)
    set_status(r, sym, DONE)
    print(f"[seed] {sym} done: {counts}")
    return DONE
