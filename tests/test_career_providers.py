"""Provider schemas and identity evidence must fail safely on changed feeds."""

import pytest

from backend.providers.career_stats import MissingCareerIdentity, parse_profile
from backend.providers.icc_careers import parse_icc_career
from test_career_summaries import source_fields, published_html


def icc_body():
    return {"data": {"profile": {"player_id": "2962", "name": "Sachin Tendulkar",
        "fullname": "Sachin Ramesh Tendulkar", "nationality": "India", "dob": "24/04/1973",
        "stats": {"format": [{"comp_type_id": "1", "last_match": {"match_date": "14/11/2013"},
            "overall": {"batting_record": {"matches": "200", "innings": "329", "not_outs": "33",
                "runs": "15921", "balls_faced": "-", "fours": "-", "sixes": "-", "fifties": "68",
                "hundreds": "51", "hs": {"score": {"text": "248", "is_no": "true"}}},
                "bowling_record": {"matches": "200", "innings": "145", "balls_bowled": "4240",
                    "runs": "2492", "wickets": "46", "maidens": "83", "four_wk_hauls": "0",
                    "five_wk_hauls": "0", "best_bowling": {"figure": {"text": "3/10"}}}}},
            {"comp_type_id": "3", "last_match": None, "overall": {"batting_record": None, "bowling_record": None}}]}}}}


def test_icc_retains_unavailable_older_fields_and_ignores_unplayed_format():
    record = parse_icc_career(icc_body(), "2962")["formats"][0]
    assert record["matches"] == 200 and record["batting"]["runs"] == 15921
    assert record["batting"]["balls_faced"] is None
    assert record["last_match_date"] == "2013-11-14"
    assert record["impact_ready"] is False


def test_icc_rejects_wrong_identity_and_impossible_counts():
    with pytest.raises(ValueError, match="identity"):
        parse_icc_career(icc_body(), "999")
    body = icc_body(); body["data"]["profile"]["stats"]["format"][0]["overall"]["batting_record"]["innings"] = "500"
    with pytest.raises(ValueError, match="innings"):
        parse_icc_career(body, "2962")


def test_icc_birth_dates_are_day_first_and_normalized_before_identity_comparison():
    body = icc_body(); body["data"]["profile"]["dob"] = "11/09/1989"
    assert parse_icc_career(body, "2962")["identity"]["date_of_birth"] == "1989-09-11"


def test_null_cricbuzz_biography_needs_matching_search_and_table_profile_id():
    fields = source_fields(); fields["playerData"] = None
    fields["battingStats"]["appIndex"] = {"webURL": "https://www.cricbuzz.com/profiles/25/sachin-tendulkar"}
    hint = {"id": "25", "name": "Sachin Tendulkar", "teamName": "India", "dob": "1973-04-24"}
    with pytest.raises(MissingCareerIdentity):
        parse_profile(published_html(fields), "25", "https://www.cricbuzz.com/profiles/25")
    result = parse_profile(published_html(fields), "25", "https://www.cricbuzz.com/profiles/25", identity_hint=hint)
    assert result["identity"]["name"] == "Sachin Tendulkar"
    fields["battingStats"]["appIndex"]["webURL"] = "https://www.cricbuzz.com/profiles/26/other-player"
    with pytest.raises(MissingCareerIdentity):
        parse_profile(published_html(fields), "25", "https://www.cricbuzz.com/profiles/25", identity_hint=hint)


def test_partial_provider_snapshot_holds_only_invalid_format():
    fields = source_fields()
    fields["battingStats"]["values"][1]["values"][3] = "999"
    result = parse_profile(published_html(fields), "25", "https://www.cricbuzz.com/profiles/25", allow_partial=True)
    assert {r["format"] for r in result["formats"]} == {"Test", "ODI", "T20"}
    assert "T20I" in result["rejected_formats"]
