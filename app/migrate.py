"""Database migrations (Alembic). `python -m app.migrate` upgrades to the latest revision.

Existing databases created by the dev-mode auto schema (create_all + add_missing_columns) are stamped at the baseline first, then upgraded.
To change the schema: edit app/models.py, then `alembic revision --autogenerate -m "what changed"`, review the file, commit it."""
from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

BASELINE = "0001"
ROOT = Path(__file__).resolve().parent.parent


def alembic_config(connection=None) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "app" / "migrations"))
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def upgrade(engine=None, revision: str = "head") -> None:
    from .db import add_missing_columns, get_engine
    eng = engine or get_engine()
    insp = inspect(eng)
    if insp.has_table("user") and not insp.has_table("alembic_version"):
        add_missing_columns(eng)  # bring a dev-mode database up to the baseline shape before stamping it
        with eng.begin() as conn:
            command.stamp(alembic_config(conn), BASELINE)
    with eng.begin() as conn:
        command.upgrade(alembic_config(conn), revision)


if __name__ == "__main__":
    upgrade()
    print("database is up to date")
