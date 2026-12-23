"""Independent provider identities protect mixed-source career summaries."""
from copy import deepcopy

import pytest

from backend.providers.career_merge import fingerprint_career, merge_icc_fallback


def summary(source, source_id, formats, *, runs=300, checked="2026-12-23T12:00:00+00:00"):
    records = []
    for fmt in formats:
        records.append({
            "format": fmt, "scope": "ipl" if fmt == "T20" else "international", "matches": 10,
            "last_match_date": "2026-12-20",
            "batting": {"innings": 10, "not_outs": 1, "runs": runs, "balls_faced": 300,
                        "highest_score": 90, "fours": 30, "sixes": 2, "fifties": 2, "hundreds": 0},
            "bowling": {"innings": 4, "balls_bowled": 120, "runs_conceded": 100, "wickets": 5,
                        "maidens": 0, "best_bowling": "2/20", "four_wickets": 0, "five_wickets": 0},
            "missing_fields": [], "impact_ready": True,
        })
    return fingerprint_career({
        "source": source, "source_player_id": str(source_id), "source_url": f"https://public-source.example/{source}/{source_id}",
        "checked_at": checked, "formats": records,
        "identity": {"name": "Sachin Tendulkar", "full_name": "Sachin Ramesh Tendulkar", "country": "India",
                     "date_of_birth": "24/04/1973" if source == "ICC" else "April 24, 1973"},
    })


def merge(primary, official, **kwargs):
    return merge_icc_fallback(primary, official, expected_icc_id="2962",
                              expected_icc_identity=summary("ICC", "2962", ["ODI"])["identity"], **kwargs)


def test_merge_fills_absent_formats_and_preserves_primary_ipl_and_overlapping_totals():
    primary = summary("Cricbuzz", "25", ["ODI", "T20"], runs=301)
    primary["rejected_formats"] = {"Test": "inconsistent published counts"}
    official = summary("ICC", "2962", ["Test", "ODI"], runs=302)
    before = deepcopy((primary, official))
    result = merge(primary, official)
    records = {row["format"]: row for row in result["formats"]}
    assert set(records) == {"Test", "ODI", "T20"}
    assert records["ODI"]["batting"]["runs"] == 301
    assert records["T20"]["batting"]["runs"] == 301
    assert records["Test"]["batting"]["runs"] == 302
    assert records["Test"]["source"] == "ICC" and records["Test"]["source_player_id"] == "2962"
    assert records["Test"]["source_url"] == official["source_url"]
    assert result["source_player_id"] == "25" and result["identity"] == primary["identity"]
    assert "rejected_formats" not in result
    assert (primary, official) == before


def test_remaining_rejected_ipl_format_is_not_cleared_by_international_fallback():
    primary = summary("Cricbuzz", "25", ["ODI"])
    primary["rejected_formats"] = {"Test": "inconsistent counts", "T20": "invalid IPL table"}
    result = merge(primary, summary("ICC", "2962", ["Test"]))
    assert result["rejected_formats"] == {"T20": "invalid IPL table"}


@pytest.mark.parametrize("mutation", ["id", "name", "birth_date", "missing_birth_date", "source"])
def test_changed_or_insufficient_fallback_identity_is_rejected(mutation):
    official = summary("ICC", "2962", ["Test"])
    if mutation == "id":
        official["source_player_id"] = "123"
    elif mutation == "source":
        official["source"] = "Other"
    elif mutation == "name":
        official["identity"].update(name="Arjun Tendulkar", full_name="Arjun Sachin Tendulkar")
    else:
        official["identity"]["date_of_birth"] = None if mutation == "missing_birth_date" else "24/04/1974"
    with pytest.raises(ValueError, match="identity changed"):
        merge(summary("Cricbuzz", "25", ["ODI"]), official)


def test_primary_and_fallback_must_still_agree_on_published_identity():
    primary = summary("Cricbuzz", "25", ["ODI"])
    primary["identity"]["date_of_birth"] = "April 24, 1974"
    with pytest.raises(ValueError, match="same player"):
        merge(primary, summary("ICC", "2962", ["Test"]))


def test_no_primary_summary_uses_reviewed_queue_metadata_and_icc_record_provenance():
    official = summary("ICC", "2962", ["Test", "ODI"])
    reviewed = summary("Cricbuzz", "25", ["ODI"])
    result = merge(None, official, primary_source_id="25", primary_source_url=reviewed["source_url"],
                   primary_identity=reviewed["identity"])
    assert result["source_player_id"] == "25" and result["source"] == "Cricbuzz"
    assert result["identity"] == reviewed["identity"]
    assert all(row["source"] == "ICC" and row["source_player_id"] == "2962" for row in result["formats"])
    with pytest.raises(ValueError, match="retained reviewed identity"):
        merge(None, official)


def test_repeated_merge_and_checked_at_changes_do_not_change_digest():
    primary = summary("Cricbuzz", "25", ["ODI"])
    official = summary("ICC", "2962", ["Test"])
    first = merge(primary, official)
    assert merge(first, official)["fingerprint"] == first["fingerprint"]
    primary["checked_at"] = "2026-12-24T12:00:00+00:00"
    official["checked_at"] = "2026-12-24T12:00:00+00:00"
    assert merge(primary, official)["fingerprint"] == first["fingerprint"]
    official["formats"][0]["batting"]["runs"] += 1
    assert merge(primary, official)["fingerprint"] != first["fingerprint"]


def test_icc_fallback_cannot_introduce_domestic_ipl_scope():
    with pytest.raises(ValueError, match="international formats only"):
        merge(summary("Cricbuzz", "25", ["ODI"]), summary("ICC", "2962", ["T20"]))
