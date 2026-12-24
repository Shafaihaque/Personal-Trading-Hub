"""
The news endpoint used to catch every error and return [], so a Yahoo failure
looked exactly like "no news" and could never be told apart in the UI or logs.
It now returns 502 on failure and caches each symbol's headlines in Redis.
"""

import json
import os

os.environ.setdefault("SECRET_KEY", "test-secret")

import pytest
from fastapi import HTTPException

from app.routers.stocks import news


def article(i, provider="Reuters", url=True):
    return {"id": str(i), "content": {
        "title": f"Headline {i}",
        "provider": {"displayName": provider} if provider else None,
        "canonicalUrl": {"url": f"https://example.com/{i}"} if url else None,
        "pubDate": "2026-12-15T12:00:00Z",
    }}


class FakeRedis:
    def __init__(self, broken=False):
        self.store, self.ttl, self.broken = {}, {}, broken

    def get(self, k):
        if self.broken:
            raise ConnectionError("redis down")
        return self.store.get(k)

    def set(self, k, v, ex=None):
        if self.broken:
            raise ConnectionError("redis down")
        self.store[k], self.ttl[k] = v, ex


@pytest.fixture
def env(monkeypatch):
    state = {"calls": 0, "result": [article(i) for i in range(12)], "error": None}

    class FakeTicker:
        def __init__(self, sym):
            state["sym"] = sym

        def get_news(self, count=10):
            state["calls"] += 1
            if state["error"]:
                raise state["error"]
            return state["result"][:count]

    r = FakeRedis()
    monkeypatch.setattr(news.yfinance, "Ticker", FakeTicker)
    monkeypatch.setattr(news, "_redis", r)
    state["redis"] = r
    return state


def test_returns_articles(env):
    got = news.get_news("aapl", limit=6)
    assert len(got) == 6
    assert got[0]["title"] == "Headline 0"
    assert got[0]["publisher"] == "Reuters"
    assert got[0]["url"] == "https://example.com/0"
    assert got[0]["published_at"] == 1797336000
    assert got[0]["time_ago"].endswith("ago")
    assert env["sym"] == "AAPL"


def test_yahoo_failure_is_502_not_empty_list(env):
    env["error"] = RuntimeError("Yahoo is down")
    with pytest.raises(HTTPException) as e:
        news.get_news("AAPL", limit=6)
    assert e.value.status_code == 502
    assert env["redis"].store == {}  # failures are not cached


def test_second_request_comes_from_cache(env):
    news.get_news("AAPL", limit=6)
    got = news.get_news("AAPL", limit=15)  # bigger limit, still one Yahoo call
    assert env["calls"] == 1
    assert len(got) == 12
    assert env["redis"].ttl["news:AAPL"] == news.CACHE_TTL


def test_no_news_is_cached_briefly(env):
    env["result"] = []
    assert news.get_news("TINY", limit=6) == []
    assert env["redis"].ttl["news:TINY"] == news.EMPTY_CACHE_TTL


def test_article_with_missing_provider_or_url_does_not_drop_the_rest(env):
    # Before, content["provider"] = None raised AttributeError and the
    # catch-all turned the whole response into [].
    env["result"] = [article(0, provider=None), article(1, url=False), article(2)]
    got = news.get_news("AAPL", limit=6)
    assert [a["title"] for a in got] == ["Headline 0", "Headline 2"]
    assert got[0]["publisher"] == ""


def test_works_without_redis(env, monkeypatch):
    monkeypatch.setattr(news, "_redis", FakeRedis(broken=True))
    assert len(news.get_news("AAPL", limit=3)) == 3
    assert len(news.get_news("AAPL", limit=3)) == 3
    assert env["calls"] == 2


def test_cached_articles_get_a_fresh_time_ago(env):
    env["redis"].store["news:AAPL"] = json.dumps([
        {"title": "Old", "publisher": "X", "url": "https://e.com", "published_at": 1000}
    ])
    got = news.get_news("AAPL", limit=6)
    assert env["calls"] == 0
    assert got[0]["time_ago"].endswith("d ago")
