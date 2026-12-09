from collections.abc import Iterator

from sqlalchemy import event, inspect, text
from sqlmodel import Session, SQLModel, create_engine

from .config import get_settings

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        url = get_settings().database_url
        kwargs = {}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        _engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):

            @event.listens_for(_engine, "connect")
            def _pragmas(dbapi_conn, _):
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.execute("PRAGMA journal_mode=WAL")
                cur.close()

    return _engine


def reset_engine() -> None:
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = None


def init_db() -> None:
    from . import models  # noqa: F401

    eng = get_engine()
    if not get_settings().auto_schema:
        from .migrate import upgrade
        upgrade(eng)
        return
    SQLModel.metadata.create_all(eng)
    add_missing_columns(eng)


def add_missing_columns(eng) -> list[str]:
    """Tiny forward-only migration: ADD COLUMN for model fields missing from an existing table (new tables come from create_all).
    Covers additive changes only; renames/drops/type changes need a real migration tool (Alembic, Phase C)."""
    added: list[str] = []
    insp = inspect(eng)
    with eng.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl_type = col.type.compile(dialect=eng.dialect)
                default = ""
                if not col.nullable:
                    py = getattr(col.type, "python_type", str)
                    default = " DEFAULT " + ("0" if py in (int, float, bool) else "'[]'" if "JSON" in ddl_type.upper() else "''")
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl_type}{default}'))
                added.append(f"{table.name}.{col.name}")
    return added


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
