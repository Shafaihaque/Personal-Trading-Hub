import json
import os
import ssl

import redis
import yfinance
from fastapi import APIRouter, HTTPException, Query
from datetime import datetime, timezone

router = APIRouter()

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
_redis_ssl = {"ssl_cert_reqs": ssl.CERT_NONE} if REDIS_URL.startswith("rediss://") else {}
_redis = redis.Redis.from_url(
    REDIS_URL, decode_responses=True, socket_timeout=2, socket_connect_timeout=2, **_redis_ssl
)

MAX_ARTICLES = 20
CACHE_TTL = 600        # 10 minutes per symbol
EMPTY_CACHE_TTL = 120  # a symbol with no news is checked again sooner


def _time_ago(ts: int) -> str:
    """Convert a Unix timestamp to a human-readable 'X ago' string."""
    now = datetime.now(timezone.utc).timestamp()
    diff = int(now - ts)
    if diff < 60:
        return "just now"
    if diff < 3600:
        return f"{diff // 60}m ago"
    if diff < 86400:
        return f"{diff // 3600}h ago"
    return f"{diff // 86400}d ago"


def _parse(a: dict) -> dict | None:
    """One yfinance article -> our shape, or None if it has no title or link."""
    content = a.get("content") or {}
    title = content.get("title") or a.get("title") or ""
    publisher = (content.get("provider") or {}).get("displayName") or a.get("publisher") or ""
    url = (content.get("canonicalUrl") or {}).get("url") or a.get("link") or ""
    pub_ts = content.get("pubDate") or a.get("providerPublishTime")
    # pubDate may be an ISO string; providerPublishTime is a Unix int
    if isinstance(pub_ts, str):
        try:
            pub_ts = int(datetime.fromisoformat(pub_ts.replace("Z", "+00:00")).timestamp())
        except ValueError:
            pub_ts = None
    if not title or not url:
        return None
    return {"title": title, "publisher": publisher, "url": url, "published_at": pub_ts}


def _cache_get(key: str):
    try:
        raw = _redis.get(key)
        return None if raw is None else json.loads(raw)
    except Exception as e:  # Redis down: just go to Yahoo
        print(f"[news] cache read failed: {e!r}")
        return None


def _cache_set(key: str, articles: list, ttl: int):
    try:
        _redis.set(key, json.dumps(articles), ex=ttl)
    except Exception as e:
        print(f"[news] cache write failed: {e!r}")


@router.get("/news/{symbol}")
def get_news(symbol: str, limit: int = Query(6, ge=1, le=MAX_ARTICLES)):
    """
    Recent news for a symbol from Yahoo (via yfinance), cached in Redis for
    10 minutes. Returns 502 when Yahoo fails, so the page can say the news is
    unavailable instead of claiming there is none.
    """
    sym = symbol.strip().upper()
    key = f"news:{sym}"

    articles = _cache_get(key)
    if articles is None:
        try:
            raw = yfinance.Ticker(sym).get_news(count=MAX_ARTICLES) or []
        except Exception as e:
            print(f"[news] Yahoo news failed for {sym}: {e!r}")
            raise HTTPException(status_code=502, detail="News is unavailable right now.")
        articles = [p for p in (_parse(a) for a in raw) if p is not None]
        _cache_set(key, articles, CACHE_TTL if articles else EMPTY_CACHE_TTL)

    # time_ago is computed per request so cached articles don't show a stale age
    return [
        {**a, "time_ago": _time_ago(a["published_at"]) if a.get("published_at") else ""}
        for a in articles[:limit]
    ]
