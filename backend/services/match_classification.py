"""Keep reviewed exhibition fixtures out of official statistics without erasing them."""

from __future__ import annotations

import json
import re

from sqlalchemy import text

from backend.services.career_records import metadata_available


def _alias(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError("Expected a trusted SQL table alias")
    return value


def classification_available(db) -> bool:
    return metadata_available(db, "match_classification", "match_id")


def official_match_clause(db, alias: str = "m") -> str:
    """Append an indexed exclusion, or keep the pre-migration read contract."""
    alias = _alias(alias)
    if not classification_available(db):
        return ""
    return (" AND NOT EXISTS (SELECT 1 FROM match_classification_reviews mc "
            f"WHERE mc.match_id={alias}.id)")


def official_matchup_clause(db, alias: str = "bbm") -> str:
    """Hold a tainted pair/format aggregate when per-match attribution is absent."""
    alias = _alias(alias)
    held = (f" AND {alias}.batter_id NOT IN (SELECT player_id FROM player_identity_reviews)"
            f" AND {alias}.bowler_id NOT IN (SELECT player_id FROM player_identity_reviews)"
            if metadata_available(db, "review") else "")
    if not classification_available(db):
        return held
    return held + f""" AND NOT EXISTS (
        SELECT 1 FROM match_classification_reviews mc
        JOIN matches cm ON cm.id=mc.match_id
        JOIN match_batting_summary cb ON cb.match_id=mc.match_id
        JOIN match_bowling_summary cw ON cw.match_id=mc.match_id AND cw.innings_id=cb.innings_id
        WHERE cm.format={alias}.format AND cb.player_id={alias}.batter_id AND cw.player_id={alias}.bowler_id
    )"""


def classification_ctes(db) -> str:
    """Affected canonical formats, after the caller defines player_identity_map.

    A legacy aggregate cannot be corrected by subtracting one visible innings:
    its denominators and ingest coverage are independent. Hold that format until
    an approved recomputation, while published career overlays remain usable.
    """
    if not classification_available(db):
        return ""
    return """, classified_player_formats AS (
        SELECT DISTINCT im.canonical_player_id AS player_id,m.format
        FROM match_classification_reviews mc JOIN matches m ON m.id=mc.match_id
        JOIN match_batting_summary b ON b.match_id=m.id
        JOIN player_identity_map im ON im.player_id=b.player_id
        UNION
        SELECT DISTINCT im.canonical_player_id AS player_id,m.format
        FROM match_classification_reviews mc JOIN matches m ON m.id=mc.match_id
        JOIN match_bowling_summary b ON b.match_id=m.id
        JOIN player_identity_map im ON im.player_id=b.player_id
    )"""


def _source_urls(evidence) -> list[str]:
    if isinstance(evidence, str):
        try:
            evidence = json.loads(evidence)
        except (ValueError, TypeError):
            evidence = {}
    urls = set()

    def visit(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"url", "source_url"} and isinstance(item, str) and item.startswith(("https://", "http://")):
                    urls.add(item)
                elif key == "source_urls" and isinstance(item, list):
                    urls.update(url for url in item if isinstance(url, str) and url.startswith(("https://", "http://")))
                else:
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(evidence)
    return sorted(urls)


def match_classification_review(db, match_id: str) -> dict | None:
    if not classification_available(db):
        return None
    row = db.execute(text("""SELECT reason,scope,evidence,reviewed_at
        FROM match_classification_reviews WHERE match_id=:mid"""), {"mid": str(match_id)}).mappings().first()
    if not row:
        return None
    return {"status": "match_classification_review", "scope": row["scope"],
            "message": row["reason"], "source_urls": _source_urls(row["evidence"]),
            "reviewed_at": str(row["reviewed_at"])}


def player_classification_review(db, player_id: str, scope: str, *, resolved=False) -> dict | None:
    """Explain a format's held catalog aggregate using its original fixtures."""
    if not classification_available(db):
        return None
    from backend.services.player_identity import identity_ctes, resolve_player_data_id
    from backend.utils.validation import format_scope_clause

    player_id = str(player_id) if resolved else resolve_player_data_id(db, str(player_id))
    _, predicate, params = format_scope_clause("m.format", scope)
    params["pid"] = player_id
    rows = db.execute(text(f"""WITH {identity_ctes(db)}, appearances AS (
        SELECT b.match_id FROM match_classification_reviews mc
        JOIN match_batting_summary b ON b.match_id=mc.match_id
        JOIN player_identity_map im ON im.player_id=b.player_id WHERE im.canonical_player_id=:pid
        UNION
        SELECT b.match_id FROM match_classification_reviews mc
        JOIN match_bowling_summary b ON b.match_id=mc.match_id
        JOIN player_identity_map im ON im.player_id=b.player_id WHERE im.canonical_player_id=:pid
    ) SELECT m.id,m.external_id,m.match_date,m.format,mc.reason,mc.scope,mc.evidence,
             ta.canonical_name AS team_a,tb.canonical_name AS team_b
      FROM appearances a JOIN matches m ON m.id=a.match_id
      JOIN match_classification_reviews mc ON mc.match_id=m.id
      LEFT JOIN teams ta ON ta.id=m.team_a_id LEFT JOIN teams tb ON tb.id=m.team_b_id
      WHERE {predicate} ORDER BY m.match_date,m.id"""), params).mappings().all()
    if not rows:
        return None
    return {"status": "match_classification_review",
            "message": "Some catalog appearances are unofficial T20 fixtures. Their legacy career aggregates are withheld pending a verified recomputation; published official career summaries remain available.",
            "reason": "; ".join(dict.fromkeys(row["reason"] for row in rows)),
            "formats": sorted({row["format"] for row in rows}),
            "match_ids": [str(row["id"]) for row in rows],
            "source_urls": sorted({url for row in rows for url in _source_urls(row["evidence"])}),
            "matches": [{"id": str(row["id"]), "external_id": row["external_id"],
                         "match_date": str(row["match_date"]), "team_a": row["team_a"], "team_b": row["team_b"],
                         "original_format": row["format"], "scope": row["scope"]} for row in rows]}
