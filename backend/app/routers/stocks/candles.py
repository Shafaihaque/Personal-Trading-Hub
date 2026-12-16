from fastapi import APIRouter, HTTPException, Depends, Query
from typing import List, Literal, Optional
from datetime import datetime, date, time, timezone, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.deps import get_db
from app.models1.models import Candle1m, Candle5m, Candle1h, Candle1d

router = APIRouter()

MARKET_TZ = ZoneInfo("America/New_York")

# How far back to look by default for each timeframe.
# 1m/5m are intraday so we default to today only.
# 1h/1d have history so we look back far enough to fill a useful chart.
_DEFAULT_LOOKBACK: dict[str, timedelta] = {
    "1m": timedelta(days=1),
    "5m": timedelta(days=1),
    "1h": timedelta(days=14),   # ~2 weeks of hourly bars
    "1d": timedelta(days=36500),  # 100 years — effectively "all rows in DB"
}

_TABLE_MAP = {
    "1m": Candle1m,
    "5m": Candle5m,
    "1h": Candle1h,
    "1d": Candle1d,
}

def latest_session_bounds(db: Session, table, symbol: str):
    """Start and end (UTC) of the New York trading day holding the symbol's
    newest bar, or None when the symbol has no bars. After the close, on
    weekends and before the first bar of a new day this is the previous
    session, so the intraday chart is never empty just because it's evening."""
    newest = db.query(func.max(table.bucket_start)).filter(table.symbol == symbol).scalar()
    if newest is None:
        return None
    if newest.tzinfo is None:
        newest = newest.replace(tzinfo=timezone.utc)
    day = newest.astimezone(MARKET_TZ).date()
    start = datetime.combine(day, time.min, tzinfo=MARKET_TZ)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=MARKET_TZ)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def row_to_dictionary(r):
    if r.open is None or r.high is None or r.low is None or r.close is None:
        return None
    o, h, l, c = float(r.open), float(r.high), float(r.low), float(r.close)
    if not all(map(lambda v: v == v, [o, h, l, c])):
        return None
    ts_ms = int(r.bucket_start.replace(tzinfo=timezone.utc).timestamp() * 1000)
    return {
        "ts": ts_ms,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": None if r.volume is None else float(r.volume),
    }

@router.get("/candles/{symbol}")
def get_candles(
    symbol: str,
    tickInterval: Literal["1m", "5m", "1h", "1d"] = Query("1m", alias="tf"),
    limit: int = Query(300, ge=1, le=2000),
    since: Optional[date] = Query(None),
    db: Session = Depends(get_db),
) -> List[dict]:
    try:
        smbl = symbol.upper()
        table = _TABLE_MAP[tickInterval]

        until_dt = None
        if since is not None:
            since_dt = datetime.combine(since, datetime.min.time(), tzinfo=timezone.utc)
        elif tickInterval in ("1m", "5m"):
            # Intraday: one whole session (today's, or the last one when the
            # market is closed) so other days never bleed into the chart.
            bounds = latest_session_bounds(db, table, smbl)
            if bounds is None:
                return []
            since_dt, until_dt = bounds
        else:
            lookback = _DEFAULT_LOOKBACK[tickInterval]
            since_dt = datetime.now(timezone.utc) - lookback

        q = (
            db.query(table)
              .filter(table.symbol == smbl)
              .filter(table.bucket_start >= since_dt)
        )
        if until_dt is not None:
            q = q.filter(table.bucket_start < until_dt)
        rows = q.order_by(table.bucket_start.desc()).limit(limit).all()

        if not rows:
            return []

        rows.reverse()
        return [d for d in (row_to_dictionary(r) for r in rows) if d is not None]

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
