"""Full international summaries from the public feed used by ICC profiles."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone

import httpx

from backend.providers.career_stats import integer, validate_format
from backend.providers.icc_profiles import ICCProfilesProvider
from backend.providers.icc_rankings import ICCRankingsProvider


def _last_date(value):
    try:
        return datetime.strptime(str(value), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def parse_icc_career(body: dict, expected_id: str, *, checked_at=None) -> dict:
    profile = (body.get("data") or {}).get("profile") or {}
    if str(profile.get("player_id")) != str(expected_id):
        raise ValueError("ICC returned a different career identity")
    records = []
    for row in (profile.get("stats") or {}).get("format") or []:
        fmt = {"1": "Test", "2": "ODI", "3": "T20I"}.get(str(row.get("comp_type_id")))
        if fmt is None:
            continue
        overall = row.get("overall") or {}
        bat = overall.get("batting_record") or {}
        bowl = overall.get("bowling_record") or {}
        matches = integer(bat.get("matches"))
        if not matches:
            continue
        bowl_matches = integer(bowl.get("matches"))
        if bowl_matches not in (None, matches):
            raise ValueError("ICC batting and bowling match counts disagree")
        batting = {key: integer(bat.get(key)) for key in (
            "innings", "not_outs", "runs", "balls_faced", "fours", "sixes", "fifties", "hundreds")}
        batting["highest_score"] = integer(((bat.get("hs") or {}).get("score") or {}).get("text"))
        bowling = {target: integer(bowl.get(key)) for key, target in (
            ("innings", "innings"), ("balls_bowled", "balls_bowled"), ("runs", "runs_conceded"),
            ("wickets", "wickets"), ("maidens", "maidens"), ("four_wk_hauls", "four_wickets"),
            ("five_wk_hauls", "five_wickets"))}
        if all(value is None for value in bowling.values()):
            bowling = dict.fromkeys(bowling, 0)
        for part in (batting, bowling):
            if part["innings"] == 0:
                for key in part:
                    if part[key] is None and key != "highest_score":
                        part[key] = 0
        best = str(((bowl.get("best_bowling") or {}).get("figure") or {}).get("text") or "")
        bowling["best_bowling"] = best if re.fullmatch(r"\d+/\d+", best) else None
        record = {"format": fmt, "scope": "international", "matches": matches,
                  "batting": batting, "bowling": bowling,
                  "last_match_date": _last_date((row.get("last_match") or {}).get("match_date"))}
        validate_format(record)
        record["missing_fields"] = [f"{part}.{key}" for part in ("batting", "bowling")
                                    for key, value in record[part].items() if value is None]
        record["impact_ready"] = (batting["balls_faced"] is not None and
                                  bowling["balls_bowled"] is not None and bowling["runs_conceded"] is not None)
        records.append(record)
    if not records:
        raise ValueError("ICC publishes no international career summary for this identity")
    result = {"source": "ICC", "source_player_id": str(expected_id),
              "source_url": f"https://www.icc-cricket.com/players/{expected_id}",
              "checked_at": checked_at or datetime.now(timezone.utc).isoformat(),
              "identity": {"name": profile.get("name"), "full_name": profile.get("fullname"),
                           "country": profile.get("nationality"), "date_of_birth": _last_date(profile.get("dob"))},
              "formats": records}
    result["fingerprint"] = hashlib.sha256(json.dumps(
        {key: value for key, value in result.items() if key != "checked_at"}, sort_keys=True).encode()).hexdigest()
    return result


class ICCCareerStatsProvider:
    def __init__(self, client: httpx.Client | None = None):
        self.client = client

    def fetch(self, player_id: str) -> dict:
        if not str(player_id).isdigit():
            raise ValueError("Invalid ICC player identifier")
        if self.client is None:
            with httpx.Client(timeout=30) as client:
                return ICCCareerStatsProvider(client).fetch(player_id)
        response = self.client.get(ICCProfilesProvider.BASE_URL, params={
            "client_id": os.getenv("ICC_RANKINGS_CLIENT_ID", ICCRankingsProvider.DEFAULT_CLIENT_ID),
            "lang": "en", "feed_format": "json", "player_id": str(player_id)})
        response.raise_for_status()
        return parse_icc_career(response.json(), player_id)
