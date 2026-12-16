import os
import ssl
from celery import Celery
from celery.schedules import crontab
from dotenv import load_dotenv

load_dotenv()

BROKER_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
INTERVAL = int(os.getenv("FETCH_INTERVAL_SECONDS", "30"))
app = Celery("trading_hub", broker=BROKER_URL)
from app.worker import tasks

app.conf.timezone = "UTC"
app.conf.enable_utc = True
app.conf.worker_concurrency = 1  # single worker prevents duplicate task execution

# Upstash uses rediss:// (TLS) — skip cert verification since we trust the URL
if BROKER_URL.startswith("rediss://"):
    app.conf.broker_use_ssl = {"ssl_cert_reqs": ssl.CERT_NONE}

app.conf.beat_schedule = {
    # Fast tick updates — runs every 20s
    "fetch-ticks": {
        "task": "fetch_ticks",
        "schedule": 20,
        # The single worker can fall behind (a seed job takes a minute or
        # more); drop stale runs instead of letting them pile up.
        "options": {"expires": 20},
    },
    # OHLCV candle refresh — takes ~35s, so run every 60s to prevent queue buildup
    "fetch-prices": {
        "task": "fetch_price_batch",
        "schedule": 60,
        "options": {"expires": 60},
    },
    # Historical backfill — runs once daily at 6 PM UTC (after US market close)
    # Keeps 1h and 1d tables fresh with the latest completed bars.
    "fetch-historical-daily": {
        "task": "fetch_historical",
        "schedule": crontab(hour=18, minute=0),
    },
}


DEFAULT_SYMBOLS = ["AAPL", "MSFT", "NVDA", "AMZN", "TSLA"]

@app.on_after_finalize.connect
def run_historical_on_startup(sender, **kwargs):
    """On worker start: seed default symbols into Redis if watched_symbols is
    empty, then kick off a full historical backfill and an immediate price fetch."""
    try:
        watched = tasks.r.smembers("watched_symbols")
        if not watched:
            seeds = [s for s in DEFAULT_SYMBOLS if s not in (tasks._ENV_SYMBOLS or [])]
            if seeds:
                tasks.r.sadd("watched_symbols", *seeds)
                print(f"[startup] seeded watched_symbols with {seeds}")
    except Exception as e:
        print(f"[startup] could not seed watched_symbols: {e}")

    tasks.fetch_ticks.delay()
    tasks.fetch_price_batch.delay()

    # Fresh install: load history for tracked symbols that have none yet.
    # (claim_queue_slot skips symbols already queued, e.g. by the beat process.)
    try:
        from app.config import SessionLocal
        from app.services.seeding import claim_queue_slot, has_history
        db = SessionLocal()
        try:
            for sym in tasks._get_symbols():
                if not has_history(db, sym) and claim_queue_slot(tasks.r, sym):
                    tasks.seed_symbol.delay(sym)
                    print(f"[startup] queued history download for {sym}")
        finally:
            db.close()
    except Exception as e:
        print(f"[startup] could not check symbol history: {e}")
    # fetch_historical is NOT run on startup — it takes 15+ min for all symbols
    # and blocks fetch_ticks/fetch_price_batch the entire time.
    # It runs once daily at 6 PM UTC via the beat crontab instead.
    # New symbols get their history from the seed_symbol task.
