"""
Run Alembic migrations programmatically (called on API startup).

The repository's migration history was replaced by a single idempotent
baseline (0001_baseline). A database that was stamped with one of the old,
now-deleted revision ids would make Alembic fail with "Can't locate
revision", so that stale stamp is cleared first; the baseline then detects
the existing tables and only adds what is missing.
"""
import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from app.config import DATABASE_URL, engine

log = logging.getLogger(__name__)
BACKEND_DIR = Path(__file__).resolve().parents[2]


def _alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", DATABASE_URL.replace("%", "%%"))
    return cfg


def _clear_unknown_revision(cfg: Config) -> None:
    known = {s.revision for s in ScriptDirectory.from_config(cfg).walk_revisions()}
    with engine.begin() as conn:
        if not inspect(conn).has_table("alembic_version"):
            return
        current = [r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version"))]
        if any(rev not in known for rev in current):
            log.warning("Clearing unknown alembic revision(s) %s before upgrade", current)
            conn.execute(text("DELETE FROM alembic_version"))


def run_migrations() -> None:
    cfg = _alembic_config()
    _clear_unknown_revision(cfg)
    command.upgrade(cfg, "head")
