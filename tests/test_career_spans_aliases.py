"""Career dates describe the same reviewed source selected for profile totals."""

from sqlalchemy import text

from backend.services.career_metadata import career_spans
from backend.routes.players import get_player
from test_career_reads import db, player, source  # noqa: F401


def link(db, alias, canonical):
    db.execute(text("""INSERT INTO player_identity_links
        (alias_player_id,canonical_player_id,evidence,created_at)
        VALUES (:alias,:canonical,'{}','2026-12-26')"""),
        {"alias": alias, "canonical": canonical})


def dated_source(db, pid, fmt, *, first, last, label, checked="2026-12-23"):
    source(db, pid, fmt)
    db.execute(text("""UPDATE player_career_records SET first_match_date=:first,
        last_match_date=:last,source=:label,source_url=:url,source_checked_at=:checked
        WHERE player_id=:pid AND format=:fmt"""),
        {"first": first, "last": last, "label": label, "url": f"https://example.com/{label}",
         "checked": checked, "pid": pid, "fmt": fmt})


def test_career_spans_share_canonical_preference_and_alias_format_fallback(db):
    canonical = player(db, "Canonical Player")
    alias = player(db, "Reviewed Alias")
    link(db, alias, canonical)
    dated_source(db, canonical, "ODI", first="2000-01-01", last="2010-01-01", label="canonical")
    dated_source(db, alias, "ODI", first="1999-01-01", last="2020-01-01", label="overlap", checked="2026-12-27")
    dated_source(db, alias, "Test", first="2001-01-01", last="2011-01-01", label="alias-test")
    dated_source(db, alias, "T20", first="2008-01-01", last="2012-01-01", label="alias-ipl")

    expected = [
        {"format": "ODI", "first_match_date": "2000-01-01", "last_match_date": "2010-01-01",
         "source": "canonical", "source_url": "https://example.com/canonical"},
        {"format": "Test", "first_match_date": "2001-01-01", "last_match_date": "2011-01-01",
         "source": "alias-test", "source_url": "https://example.com/alias-test"},
    ]
    for pid in (canonical, alias):
        assert career_spans(db, pid, "International") == expected
        assert career_spans(db, pid, "Test") == [expected[1]]
        assert get_player(pid, "International", db)["career_spans"] == expected
    assert career_spans(db, canonical, "T20")[0]["source"] == "alias-ipl"
    assert db.execute(text("SELECT COUNT(*) FROM player_career_records")).scalar() == 4


def test_career_spans_resolve_empty_published_id_alias_and_keep_unknown_dates(db):
    canonical = player(db, "Published Owner", "123")
    alias = player(db, "Empty Published Alias", "123")
    source(db, canonical, "ODI", last_match_date=None)

    assert career_spans(db, alias, "International") == [
        {"format": "ODI", "first_match_date": None, "last_match_date": None,
         "source": "Published source", "source_url": "https://example.com/player/1"},
    ]


def test_held_source_cannot_supply_career_spans_through_a_reviewed_alias(db):
    canonical = player(db, "Canonical Player")
    alias = player(db, "Held Alias")
    link(db, alias, canonical)
    dated_source(db, canonical, "ODI", first="2000-01-01", last="2010-01-01", label="canonical")
    dated_source(db, alias, "Test", first="2001-01-01", last="2011-01-01", label="held-test")
    db.execute(text("""INSERT INTO player_identity_reviews(player_id,reason,evidence,created_at)
        VALUES (:id,'Ambiguous published identity','{}','2026-12-26')"""), {"id": alias})

    assert [row["format"] for row in career_spans(db, canonical, "International")] == ["ODI"]
    assert career_spans(db, alias, "International") == []
    assert db.execute(text("SELECT COUNT(*) FROM player_career_records")).scalar() == 2
