"""
Database engine and session factory.

Call `init_db(db_path)` once at startup (from main.py).
Then use `get_session()` everywhere else:

    from finance_rag.database import get_session
    with get_session() as session:
        ...
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from finance_rag.models import Base

_engine: Engine | None = None
_SessionLocal: sessionmaker | None = None


def init_db(db_path: str) -> None:
    """
    Initialise the SQLAlchemy engine and create all tables.
    Must be called once before any session is requested.
    """
    global _engine, _SessionLocal

    _engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        echo=False,
    )

    # Mirror the pragmas already used in setup_db.get_db_connection
    @event.listens_for(_engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # Table creation and migrations are handled by setup_db.setup_tables.
    # SQLAlchemy just needs the engine to be ready for sessions.
    _SessionLocal = sessionmaker(bind=_engine, autocommit=False, autoflush=False)


def get_engine() -> Engine:
    if _engine is None:
        raise RuntimeError("Database not initialised — call init_db(db_path) first.")
    return _engine


@contextmanager
def get_session() -> Generator[Session, None, None]:
    """Context manager that yields a SQLAlchemy Session and commits on success."""
    if _SessionLocal is None:
        raise RuntimeError("Database not initialised — call init_db(db_path) first.")
    session: Session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
