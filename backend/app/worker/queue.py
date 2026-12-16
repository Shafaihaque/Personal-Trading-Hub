"""
A send-only Celery client for the API process.

Importing app.worker.celery_app here would also import the worker's tasks and
its startup hooks; this client just puts tasks on the broker by name.
"""

import os
import ssl

from celery import Celery

_BROKER_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
_client = Celery("trading_hub_api", broker=_BROKER_URL)
if _BROKER_URL.startswith("rediss://"):
    _client.conf.broker_use_ssl = {"ssl_cert_reqs": ssl.CERT_NONE}


def queue_seed(symbol: str):
    # expires: if the worker is down for an hour, drop the job rather than run it late
    _client.send_task("seed_symbol", args=[symbol], expires=60 * 60)
