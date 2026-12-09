"""Alembic: the baseline builds the full schema, matches the models exactly, and adopts databases created in dev mode."""
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlmodel import SQLModel

from app import models  # noqa: F401
from app.migrate import BASELINE, upgrade


def table_names(eng):
    return {t for t in inspect(eng).get_table_names() if t != "alembic_version"}


def version(eng):
    with eng.connect() as c:
        return c.execute(text("select version_num from alembic_version")).scalar()


def test_baseline_builds_schema_and_matches_models(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/m.db")
    upgrade(eng)
    assert table_names(eng) == set(SQLModel.metadata.tables)
    assert version(eng) == BASELINE
    with eng.connect() as conn:  # a model change without a migration fails here
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": False}), SQLModel.metadata)
    assert diff == [], f"models and migrations have drifted: {diff}"
    upgrade(eng)  # idempotent
    assert version(eng) == BASELINE


def test_dev_mode_database_is_adopted_not_recreated(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/dev.db")
    SQLModel.metadata.create_all(eng)
    with eng.begin() as c:
        c.execute(text("ALTER TABLE assessment DROP COLUMN predicted_percent"))  # an older dev database missing a newer column
    upgrade(eng)
    assert version(eng) == BASELINE
    assert "predicted_percent" in {c["name"] for c in inspect(eng).get_columns("assessment")}
