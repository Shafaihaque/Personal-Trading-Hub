import os

import redis
import yfinance
from fastapi import APIRouter, Query, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.deps import get_db
from app.services import seeding
from app.services.seeding import WATCHED_KEY, has_history, normalize_symbol
from app.worker.queue import queue_seed

router = APIRouter()

import ssl as _ssl
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
_redis_ssl = {"ssl_cert_reqs": _ssl.CERT_NONE} if REDIS_URL.startswith("rediss://") else {}
_redis = redis.Redis.from_url(REDIS_URL, decode_responses=True, **_redis_ssl)


@router.get("/symbols/verify")
def verify_symbol(symbol: str = Query(...)):
    """
    Check whether a ticker symbol is valid by asking yfinance for its
    latest price. Returns valid=True plus the current price if found,
    valid=False otherwise. Used by the frontend watchlist add flow.
    """
    sym = symbol.strip().upper()

    if not sym or len(sym) > 10:
        return {"valid": False, "symbol": sym, "error": "Invalid symbol format"}

    try:
        fi = yfinance.Ticker(sym).fast_info
        price = fi.last_price

        if price is None:
            return {"valid": False, "symbol": sym, "error": "Symbol not found"}

        return {"valid": True, "symbol": sym, "price": round(float(price), 2)}

    except Exception as e:
        return {"valid": False, "symbol": sym, "error": str(e)}


@router.post("/symbols/seed", status_code=202)
def seed_symbol(response: Response, symbol: str = Query(...), db: Session = Depends(get_db)):
    """
    Called when a symbol is added to a watchlist. Queues a worker job that
    loads its history and then adds it to the symbols the worker keeps
    updated; returns right away. Poll GET /symbols/seed/status for progress.

    200 {"status": "done"}             history already loaded
    202 {"status": "queued"|"running"}  a job is queued or running
    """
    sym = normalize_symbol(symbol)
    if sym is None:
        raise HTTPException(status_code=422, detail="Invalid symbol")

    if has_history(db, sym):
        # Loaded before (e.g. Redis was reset since): just track it again.
        try:
            _redis.sadd(WATCHED_KEY, sym)
        except Exception as e:
            print(f"[seed] Redis error (non-fatal): {e!r}")
        response.status_code = 200
        return {"symbol": sym, "status": seeding.DONE}

    try:
        if seeding.claim_queue_slot(_redis, sym):
            queue_seed(sym)
            return {"symbol": sym, "status": seeding.QUEUED}
        return {"symbol": sym, "status": seeding.get_status(_redis, sym) or seeding.QUEUED}
    except Exception as e:
        print(f"[seed] could not queue {sym}: {e!r}")
        try:
            _redis.delete(seeding.status_key(sym))
        except Exception:
            pass
        raise HTTPException(status_code=503, detail="Could not queue the download, try again shortly")


@router.get("/symbols/seed/status")
def seed_status(symbol: str = Query(...), db: Session = Depends(get_db)):
    """queued, running, done, failed, or none (never requested)."""
    sym = normalize_symbol(symbol)
    if sym is None:
        raise HTTPException(status_code=422, detail="Invalid symbol")
    try:
        status = seeding.get_status(_redis, sym)
    except Exception as e:
        print(f"[seed] Redis error (non-fatal): {e!r}")
        status = None
    if status is None:
        status = seeding.DONE if has_history(db, sym) else "none"
    return {"symbol": sym, "status": status}
