"""Published career dates and biographies must stay source-bound and repeatable."""

from copy import deepcopy

import pytest

from backend.providers.career_stats import parse_profile
from backend.providers.icc_careers import parse_icc_career
from backend.providers.profile_metadata import (
    career_span,
    cricbuzz_profile_metadata,
    icc_catalog_metadata,
    icc_profile_metadata,
    published_date,
)
from test_career_providers import icc_body
from test_career_summaries import published_html, source_fields


def cb_snapshot(fields, **kwargs):
    return parse_profile(published_html(fields), "25",
        "https://www.cricbuzz.com/profiles/25/sachin-tendulkar", **kwargs)


def by_format(snapshot):
    return {row["format"]: row for row in snapshot["formats"]}


def career_facts(snapshot):
    return [{key: row[key] for key in ("format", "scope", "matches", "batting", "bowling",
                                      "missing_fields", "impact_ready")}
            for row in snapshot["formats"]]


def test_cricbuzz_exact_debuts_are_format_scoped_including_ipl():
    fields = source_fields()
    # These are the actual published career-row date shapes, including a
    # Champions League row that must never become an international debut.
    fields["playerCareerData"]["values"] = [
        {"name": "test", "debut": "vs Pakistan,  1989-11-15, National Stadium",
         "lastPlayed": "vs West Indies,  2013-11-14, Wankhede Stadium"},
        {"name": "odi", "debut": "vs Pakistan,  1989-12-18, Jinnah Stadium",
         "lastPlayed": "vs Pakistan,  2012-03-18, Mirpur"},
        {"name": "t20", "debut": "vs South Africa,  2006-12-01, Johannesburg",
         "lastPlayed": "vs South Africa,  2006-12-01, Johannesburg"},
        {"name": "ipl", "debut": "vs CSK,  2008-05-14, Wankhede Stadium",
         "lastPlayed": "vs SRH,  2013-05-13, Wankhede Stadium"},
        {"name": "cl", "debut": "vs Lions,  2010-09-10, Johannesburg"},
    ]
    rows = by_format(cb_snapshot(fields))
    assert {fmt: row["first_match_date"] for fmt, row in rows.items()} == {
        "Test": "1989-11-15", "ODI": "1989-12-18", "T20I": "2006-12-01", "T20": "2008-05-14"}
    assert rows["Test"]["last_match_date"] == "2013-11-14"
    assert rows["T20I"]["last_match_date"] == "2006-12-01"
    assert rows["T20"]["scope"] == "ipl"
    assert career_facts(cb_snapshot(fields)) == career_facts(cb_snapshot(source_fields()))


@pytest.mark.parametrize("debut, issue", [
    ("vs Pakistan,  1989-02-30, Karachi", "invalid_published_debut_date"),
    ("vs Pakistan,  1989, Karachi", "invalid_published_debut_date"),
    ("vs Pakistan,  1989-11-15 or 1989-11-16", "invalid_published_debut_date"),
    ("vs Pakistan,  2014-01-01, Karachi", "debut_after_last_match"),
    ("vs Pakistan,  1960-01-01, Karachi", "debut_before_birth_date"),
])
def test_bad_cricbuzz_debut_does_not_replace_known_dates_or_valid_career_facts(debut, issue):
    fields = source_fields()
    fields["playerCareerData"]["values"][0]["debut"] = debut
    row = by_format(cb_snapshot(fields))["Test"]
    assert row["first_match_date"] is None
    assert row["last_match_date"] == "2013-11-14"
    assert issue in row["metadata_issues"]
    assert row["matches"] == 200 and row["batting"]["runs"] == 15921


def test_cricbuzz_first_played_is_explicit_evidence_but_conflicting_or_duplicate_rows_are_held():
    fields = source_fields()
    row = fields["playerCareerData"]["values"][0]
    row["firstPlayed"] = "vs Pakistan,  1989-11-15, National Stadium"
    assert by_format(cb_snapshot(fields))["Test"]["first_match_date"] == "1989-11-15"
    row["debut"] = "vs Pakistan,  1989-11-16, National Stadium"
    held = by_format(cb_snapshot(fields))["Test"]
    assert held["first_match_date"] is None
    assert "conflicting_published_debut_dates" in held["metadata_issues"]
    fields["playerCareerData"]["values"].append(deepcopy(row))
    held = by_format(cb_snapshot(fields))["Test"]
    assert held["first_match_date"] is None and held["last_match_date"] is None
    assert "duplicate_published_career_format" in held["metadata_issues"]


def test_unpublished_cricbuzz_debut_stays_unknown_and_search_identity_has_no_inferred_role():
    fields = source_fields()
    fields["playerData"] = None
    fields["battingStats"]["appIndex"] = {"webURL": "https://www.cricbuzz.com/profiles/25/sachin-tendulkar"}
    result = cb_snapshot(fields, identity_hint={"id": "25", "name": "Sachin Tendulkar",
        "teamName": "India", "dob": "1973-04-24"})
    assert all(row["first_match_date"] is None for row in result["formats"])
    assert result["profile_fields"] == {"date_of_birth": "1973-04-24"}
    assert result["profile_fields_source"]["representation"] == "search"
    assert result["identity"]["date_of_birth"] == "1973-04-24"


def test_icc_exact_per_format_debut_does_not_fill_missing_historical_balls():
    body = icc_body()
    body["data"]["profile"]["stats"]["format"][0]["debut"] = {"match_date": "15/11/1989"}
    row = parse_icc_career(body, "2962")["formats"][0]
    assert row["first_match_date"] == "1989-11-15"
    assert row["last_match_date"] == "2013-11-14"
    assert row["batting"]["balls_faced"] is None
    assert row["impact_ready"] is False
    assert row["metadata_issues"] == []
    assert career_facts(parse_icc_career(body, "2962")) == career_facts(parse_icc_career(icc_body(), "2962"))


@pytest.mark.parametrize("raw, issue", [
    ("31/02/1989", "invalid_published_debut_date"),
    ("1989", "invalid_published_debut_date"),
    ("01/01/2014", "debut_after_last_match"),
    ("01/01/1960", "debut_before_birth_date"),
])
def test_invalid_icc_debut_stays_unknown_without_losing_usable_career_summary(raw, issue):
    body = icc_body()
    body["data"]["profile"]["stats"]["format"][0]["debut"] = {"match_date": raw}
    row = parse_icc_career(body, "2962")["formats"][0]
    assert row["first_match_date"] is None
    assert row["last_match_date"] == "2013-11-14"
    assert issue in row["metadata_issues"]
    assert row["batting"]["runs"] == 15921


def test_global_international_debut_and_catalog_first_class_year_cannot_fill_format_debuts():
    body = icc_body()
    body["data"]["profile"]["international_debut"] = {"comp_type_id": "2", "match_date": "18/12/1989"}
    assert parse_icc_career(body, "2962")["formats"][0]["first_match_date"] is None
    catalog = icc_catalog_metadata({"id": "2962", "skill": "Batsman", "debut": "1988",
        "date_of_birth": "04/24/1973"})
    assert catalog["profile_fields"] == {"role": "batsman", "date_of_birth": "1973-04-24"}
    assert "first_match_date" not in catalog and "debut" not in catalog["profile_fields"]


def test_icc_detail_and_catalog_use_their_documented_different_date_conventions():
    detail = icc_profile_metadata({"dob": "11/09/1989"}, "139", "https://www.icc-cricket.com/players/139")
    catalog = icc_catalog_metadata({"id": "139", "date_of_birth": "09/11/1989"})
    assert detail["profile_fields"]["date_of_birth"] == "1989-09-11"
    assert catalog["profile_fields"]["date_of_birth"] == "1989-09-11"
    assert published_date("11/09/1989", convention="icc_catalog") == "1989-11-09"
    assert published_date("04/24/1973", convention="icc_profile") is None
    with pytest.raises(ValueError, match="explicit"):
        published_date("11/09/1989", convention="guess")


@pytest.mark.parametrize("published, role, detail", [
    ("Batsman", "batsman", None), ("Batter", "batsman", None),
    ("Bowler", "bowler", None), ("All-Rounder", "allrounder", None),
    ("Batting Allrounder", "allrounder", "batting_allrounder"),
    ("Bowling All-Rounder", "allrounder", "bowling_allrounder"),
    ("WK-Batsman", "wicketkeeper", None),
])
def test_published_roles_preserve_source_specific_allrounder_granularity(published, role, detail):
    result = cricbuzz_profile_metadata({"role": published}, "25", "https://www.cricbuzz.com/profiles/25")
    assert result["profile_fields"]["role"] == role
    assert result["profile_fields"].get("role_detail") == detail
    assert result["profile_fields_source"]["published_role"] == published


def test_conflicting_published_roles_are_held_but_nonconflicting_subtypes_are_retained():
    profile = {"player_skill": {"text": "All-Rounder", "role": "Bowling Allrounder"}}
    result = icc_profile_metadata(profile, "1555", "https://www.icc-cricket.com/players/1555")
    assert result["profile_fields"] == {"role": "allrounder", "role_detail": "bowling_allrounder"}
    profile["player_skill"]["text"] = "Batter"
    result = icc_profile_metadata(profile, "1555", "https://www.icc-cricket.com/players/1555")
    assert "role" not in result["profile_fields"]
    assert "conflicting_published_roles" in result["metadata_issues"]


def test_metadata_stays_plain_text_and_unknowns_do_not_become_guessed_traits():
    profile = {"player_skill": {"text": '<a href="https://example.com">Batsman</a>'},
        "batting_style": {"text": "Right Handed"}, "bowling_style": {"text": "Off break"},
        "dob": "24/04/1973"}
    result = icc_profile_metadata(profile, "2962", "https://www.icc-cricket.com/players/2962")
    assert result["profile_fields"] == {"role": "batsman", "batting_style": "Right-hand bat",
        "bowling_style": "Off break", "bowling_type": "spin", "date_of_birth": "1973-04-24"}
    assert result["profile_fields_source"]["published_role"] == "Batsman"
    profile["player_skill"]["text"] = '&lt;a href="https://example.com"&gt;Batter&lt;/a&gt;'
    escaped = icc_profile_metadata(profile, "2962", "https://www.icc-cricket.com/players/2962")
    assert escaped["profile_fields_source"]["published_role"] == "Batter"
    assert escaped["profile_fields"]["role"] == "batsman"
    profile = {"player_skill": {"text": "Unknown"}, "batting_style": {"text": "N/A"},
        "bowling_style": {"text": "Not recorded"}, "dob": "1973"}
    result = icc_profile_metadata(profile, "2962", "https://www.icc-cricket.com/players/2962")
    assert result["profile_fields"] == {}
    assert result["metadata_issues"] == ["invalid_published_birth_date"]


def test_source_updated_timestamp_is_preserved_without_guessing_timezone_or_using_response_clock():
    body = icc_body()
    body["data"].update(updated_timestamp="31/07/2026 14:07:05")
    body["meta"] = {"timestamp": {"utc_time": "12/23/2026 3:33:36 PM"}}
    first = parse_icc_career(body, "2962", checked_at="2026-12-23T12:00:00+00:00")
    body["meta"]["timestamp"]["utc_time"] = "12/24/2026 3:33:36 PM"
    second = parse_icc_career(body, "2962", checked_at="2026-12-24T12:00:00+00:00")
    assert first["source_updated_raw"] == "31/07/2026 14:07:05"
    assert "source_updated_at" not in first
    assert "checked_at" not in first["profile_fields_source"]
    assert first["fingerprint"] == second["fingerprint"]
    cb_first = cb_snapshot(source_fields(), checked_at=first["checked_at"])
    cb_second = cb_snapshot(source_fields(), checked_at=second["checked_at"])
    assert cb_first["fingerprint"] == cb_second["fingerprint"]
    assert cb_first["source_updated_raw"] is None


def test_known_debut_can_stand_alone_without_inventing_a_last_match():
    span, issues = career_span("1989-11-15", None, birth_date="1973-04-24")
    assert span == {"first_match_date": "1989-11-15", "last_match_date": None}
    assert issues == []
