"""Shared, stdlib-only window and reviewed-scope rules for compact imports."""

from calendar import monthrange
from datetime import date
import re
import sqlite3


def rolling_window_start(today=None):
    today = today or date.today()
    month_index = today.year * 12 + today.month - 1 - 18
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    return date(year, month, min(today.day, monthrange(year, month)[1]))


def table_available(db, table):
    if not re.fullmatch(r"[a-z_]+", table):
        raise ValueError("expected a trusted table name")
    if isinstance(db, sqlite3.Connection):
        return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None
    # Adapters are scoped to one transaction, so table availability cannot leak
    # between deployments or outlive the connection that observed it.
    cache = getattr(db, "_scorecard_table_cache", None)
    if cache is None:
        cache = {}
        db._scorecard_table_cache = cache
    if table not in cache:
        cache[table] = db.execute("SELECT to_regclass(?)", (f"public.{table}",)).fetchone()[0] is not None
    return cache[table]


def _alias(alias):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", alias):
        raise ValueError("expected a trusted table alias")
    return alias


def official_match_clause(db, alias="m"):
    alias = _alias(alias)
    if not table_available(db, "match_classification_reviews"):
        return ""
    return (" AND NOT EXISTS (SELECT 1 FROM match_classification_reviews classification "
            f"WHERE classification.match_id = {alias}.id)")


def eligible_player_clause(db, alias):
    alias = _alias(alias)
    if not table_available(db, "player_identity_reviews"):
        return ""
    return (" AND NOT EXISTS (SELECT 1 FROM player_identity_reviews identity_review "
            f"WHERE identity_review.player_id = {alias}.player_id)")


def identity_holds(db):
    if not table_available(db, "player_identity_reviews"):
        return set()
    return {str(row[0]) for row in db.execute("SELECT player_id FROM player_identity_reviews").fetchall()}
