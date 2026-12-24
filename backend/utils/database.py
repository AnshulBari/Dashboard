"""
Database Connection Management
==============================

Manages SQLAlchemy connection pool and session lifecycle.

Uses environment variables:
- DATABASE_URL: PostgreSQL connection string
  Default: sqlite:///data/cricket_intelligence.db (local dev)
"""

import os
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from sqlalchemy.pool import NullPool

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "sqlite:///data/cricket_intelligence.db"
)

# SQLAlchemy's default PostgreSQL driver may change between releases.
# Crease ships psycopg2, so resolve generic URLs explicitly to that driver.
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg2://", 1)

IS_SQLITE = DATABASE_URL.startswith("sqlite")
if IS_SQLITE:
    # FastAPI executes blocking database handlers in worker threads. A request
    # still owns one Session, but dependency cleanup may use another worker.
    pool_options = {"connect_args": {"check_same_thread": False}}
elif os.getenv("VERCEL"):
    # Each serverless instance has its own engine. Release idle connections
    # back to Supabase's session pool instead of retaining them per instance.
    pool_options = {"poolclass": NullPool}
else:
    pool_options = {"pool_size": 5, "max_overflow": 10}

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    **pool_options,
    echo=False,
)

# Enable WAL mode for SQLite (better concurrency)
if IS_SQLITE:
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Base class for all ORM models."""
    pass


def init_db():
    """Create all tables if they don't exist."""
    # Import models here so DeclarativeBase metadata is populated even when
    # init_db is called directly by a setup script or test.
    from backend.models import entities  # noqa: F401

    Base.metadata.create_all(bind=engine)
    if IS_SQLITE:
        # Older local catalogs predate the model's ICC identity column. Keep
        # them readable when published profile metadata is imported.
        columns = {column["name"] for column in inspect(engine).get_columns("players")}
        if "icc_id" not in columns:
            with engine.begin() as connection:
                connection.exec_driver_sql("ALTER TABLE players ADD COLUMN icc_id VARCHAR(50)")
        career_columns = {column["name"] for column in inspect(engine).get_columns("player_career_records")}
        if "first_match_date" not in career_columns:
            with engine.begin() as connection:
                connection.exec_driver_sql("ALTER TABLE player_career_records ADD COLUMN first_match_date DATE")


def close_db():
    """Dispose of the connection pool."""
    engine.dispose()


def get_db():
    """
    Dependency for FastAPI route handlers.
    Yields a database session and ensures proper cleanup.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
