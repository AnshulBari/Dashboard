"""Read published full-career summary tables, never deliveries or live scores.

The Cricbuzz profile page publishes the same structured batting/bowling tables
in its server-rendered React response. Only published identities, biographies
and summary facts are retained. Requests run in offline/scheduled ingestion,
never a profile view.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

from backend.providers.profile_metadata import career_span, cricbuzz_profile_metadata, published_date

FORMAT_HEADERS = {"Test": "Test", "ODI": "ODI", "T20": "T20I", "T20I": "T20I", "IPL": "T20"}
BAT_FIELDS = {"Innings": "innings", "Runs": "runs", "Balls": "balls_faced", "Highest": "highest_score",
              "Not Out": "not_outs", "Fours": "fours", "Sixes": "sixes", "50s": "fifties", "100s": "hundreds"}
BOWL_FIELDS = {"Innings": "innings", "Balls": "balls_bowled", "Runs": "runs_conceded", "Maidens": "maidens",
               "Wickets": "wickets", "4w": "four_wickets", "5w": "five_wickets"}


class MissingCareerIdentity(ValueError):
    pass


def integer(value):
    value = str(value).strip().replace(",", "") if value is not None else ""
    if value in {"", "-", "--", "N/A"}:
        return None
    if not re.fullmatch(r"\d+\*?", value):
        raise ValueError(f"Unexpected career count: {value!r}")
    return int(value.rstrip("*"))


def _structured_fields(html: str) -> dict:
    chunks = []
    for raw in re.findall(r"self\.__next_f\.push\((.*?)\)</script>", html, re.S):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if len(value) > 1 and isinstance(value[1], str):
            chunks.append(value[1])
    stream = "".join(chunks)
    decoder = json.JSONDecoder()
    result = {}
    for field in ("playerData", "battingStats", "bowlingStats", "playerCareerData"):
        match = re.search(r'"' + field + r'"\s*:\s*', stream)
        if match:
            value, _ = decoder.raw_decode(stream[match.end():])
            if isinstance(value, dict):
                result[field] = value
    if not all(field in result for field in ("battingStats", "bowlingStats")):
        raise ValueError("Published career tables are unavailable or their structure changed")
    return result


def _table(table: dict) -> dict[str, dict]:
    headers = table.get("headers")
    rows = table.get("values")
    if not isinstance(headers, list) or not isinstance(rows, list) or len(set(headers)) != len(headers):
        raise ValueError("Malformed career table headers")
    result = {FORMAT_HEADERS[h]: {} for h in headers[1:] if h in FORMAT_HEADERS}
    if len(result) != sum(h in FORMAT_HEADERS for h in headers[1:]):
        raise ValueError("Career table contains ambiguous format columns")
    labels = set()
    for row in rows:
        values = row.get("values")
        if not isinstance(values, list) or len(values) != len(headers) or values[0] in labels:
            raise ValueError("Malformed or duplicated career table row")
        labels.add(values[0])
        for index, header in enumerate(headers[1:], 1):
            if header in FORMAT_HEADERS:
                result[FORMAT_HEADERS[header]][values[0]] = values[index]
    return result


def validate_format(record: dict) -> None:
    matches = record["matches"]
    bat, bowl = record["batting"], record["bowling"]
    if record["format"] not in {"Test", "ODI", "T20I", "T20"} or record["scope"] != ("ipl" if record["format"] == "T20" else "international"):
        raise ValueError("Career scope does not match the format")
    for values in ({"matches": matches}, bat, {key: value for key, value in bowl.items() if key != "best_bowling"}):
        if any(value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0) for value in values.values()):
            raise ValueError("Career counts must be nonnegative integers")
    if matches <= 0:
        raise ValueError("A career record needs a positive match count")
    max_innings = matches * (2 if record["format"] == "Test" else 1)
    for part in (bat, bowl):
        if part["innings"] is None or part["innings"] > max_innings:
            raise ValueError("Career innings exceed the format's match count")
    if bat["not_outs"] is None or bat["not_outs"] > bat["innings"]:
        raise ValueError("Career not-outs exceed batting innings")
    if bat["runs"] is None or bowl["wickets"] is None:
        raise ValueError("Career run/wicket totals are missing")
    if bat["highest_score"] is not None and bat["highest_score"] > bat["runs"]:
        raise ValueError("Highest score exceeds career runs")
    if bowl["wickets"] > 10 * bowl["innings"]:
        raise ValueError("Career wickets exceed possible innings wickets")
    if bat["fours"] is not None and bat["sixes"] is not None:
        if 4 * bat["fours"] + 6 * bat["sixes"] > bat["runs"]:
            raise ValueError("Boundaries exceed career runs")
    if bat["fifties"] is not None and bat["hundreds"] is not None:
        if bat["fifties"] + bat["hundreds"] > bat["innings"]:
            raise ValueError("Career milestones exceed innings")
    if bowl["balls_bowled"] is not None and bowl["wickets"] > bowl["balls_bowled"]:
        raise ValueError("Career wickets exceed legal deliveries")
    if bat["innings"] == 0 and bat["runs"] != 0:
        raise ValueError("Runs without a batting innings")
    if bowl["innings"] == 0 and bowl["wickets"] != 0:
        raise ValueError("Wickets without a bowling innings")


def _career_date(value):
    """Cricbuzz's career rows contain one explicit ISO match date in text."""
    if not isinstance(value, str) or not value.strip():
        return None, False
    found = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", value))
    if len(found) != 1:
        return None, True
    parsed = published_date(next(iter(found)), convention="cricbuzz")
    return parsed, parsed is None


def parse_profile(html: str, expected_id: str, source_url: str, *, checked_at: str | None = None,
                  identity_hint: dict | None = None, allow_partial: bool = False) -> dict:
    fields = _structured_fields(html)
    identity = fields.get("playerData")
    identity_representation = "profile"
    if not identity:
        published_url = fields["battingStats"].get("appIndex", {}).get("webURL", "")
        if not identity_hint or str(identity_hint.get("id")) != str(expected_id) or not re.search(r"/profiles/" + re.escape(str(expected_id)) + r"(?:/|$)", published_url):
            raise MissingCareerIdentity("Published career tables require a corresponding player-search identity")
        identity = {"id": expected_id, "name": identity_hint["name"], "fullName": identity_hint["name"],
                    "intlTeam": identity_hint.get("teamName"), "DoBFormat": identity_hint.get("dob")}
        identity_representation = "search"
    if str(identity.get("id")) != str(expected_id):
        raise ValueError("Career source returned a different player identity")
    metadata = cricbuzz_profile_metadata(identity, str(expected_id), source_url, representation=identity_representation)
    batting, bowling = _table(fields["battingStats"]), _table(fields["bowlingStats"])
    spans, span_issues = {}, {}
    for row in fields.get("playerCareerData", {}).get("values", []):
        if not isinstance(row, dict):
            continue
        fmt = {"test": "Test", "odi": "ODI", "t20": "T20I", "t20i": "T20I", "ipl": "T20"}.get(row.get("name"))
        if not fmt:
            continue
        first, bad_first = _career_date(row.get("debut"))
        alternate, bad_alternate = _career_date(row.get("firstPlayed"))
        last, bad_last = _career_date(row.get("lastPlayed"))
        issues = []
        if bad_first or bad_alternate:
            issues.append("invalid_published_debut_date")
        if bad_last:
            issues.append("invalid_published_last_match_date")
        if first and alternate and first != alternate:
            first = None
            issues.append("conflicting_published_debut_dates")
        else:
            first = first or alternate
        span, ordering_issues = career_span(first, last, birth_date=metadata["profile_fields"].get("date_of_birth"))
        issues.extend(ordering_issues)
        if fmt in spans:
            span = {"first_match_date": None, "last_match_date": None}
            issues.append("duplicate_published_career_format")
        spans[fmt], span_issues[fmt] = span, issues
    result = []
    rejected = {}
    for fmt, raw_bat in batting.items():
        try:
            raw_bowl = bowling.get(fmt, {})
            if not {"Matches", "Innings", "Runs", "Balls", "Not Out"}.issubset(raw_bat):
                raise ValueError("Batting career table is missing required rows")
            if not {"Matches", "Innings", "Runs", "Balls", "Wickets"}.issubset(raw_bowl):
                raise ValueError("Bowling career table is missing required rows")
            matches = integer(raw_bat.get("Matches"))
            bowl_matches = integer(raw_bowl.get("Matches"))
            if not matches:
                if bowl_matches:
                    raise ValueError("Batting and bowling match counts disagree")
                continue
            if bowl_matches not in (None, matches):
                raise ValueError("Batting and bowling match counts disagree")
            bat = {target: integer(raw_bat.get(label)) for label, target in BAT_FIELDS.items()}
            bowl = {target: integer(raw_bowl.get(label)) for label, target in BOWL_FIELDS.items()}
            # A blank bowling summary is explicitly absence of a bowling appearance
            # only when the source supplies no bowling counts for a played format.
            if all(value is None for value in bowl.values()):
                bowl = dict.fromkeys(bowl, 0)
            if bat["innings"] == 0:
                for key in ("runs", "balls_faced", "not_outs", "fours", "sixes", "fifties", "hundreds"):
                    bat[key] = 0 if bat[key] is None else bat[key]
            if bowl["innings"] == 0:
                for key in ("balls_bowled", "runs_conceded", "wickets", "maidens", "four_wickets", "five_wickets"):
                    bowl[key] = 0 if bowl[key] is None else bowl[key]
            best = str(raw_bowl.get("BBI") or "").strip()
            bowl["best_bowling"] = best if re.fullmatch(r"\d+/\d+", best) else None
            record = {"format": fmt, "scope": "ipl" if fmt == "T20" else "international",
                      "matches": matches, "batting": bat, "bowling": bowl,
                      **spans.get(fmt, {"first_match_date": None, "last_match_date": None}),
                      "metadata_issues": span_issues.get(fmt, [])}
            validate_format(record)
            record["missing_fields"] = [f"{part}.{key}" for part in ("batting", "bowling")
                                        for key, value in record[part].items() if value is None]
            # Missing optional boundary figures stay unknown; they are never filled
            # using the old partial catalog. Impact needs these core exposure fields.
            record["impact_ready"] = bat["balls_faced"] is not None and bowl["balls_bowled"] is not None and bowl["runs_conceded"] is not None
            result.append(record)
        except ValueError as exc:
            if not allow_partial:
                raise
            rejected[fmt] = str(exc)
    if not result:
        raise ValueError("No published international or IPL career statistics")
    payload = {
        "source": "Cricbuzz", "source_player_id": str(expected_id), "source_url": source_url,
        "checked_at": checked_at or datetime.now(timezone.utc).isoformat(),
        "identity": {"name": identity.get("name"), "full_name": identity.get("fullName"),
                     "country": identity.get("intlTeam"), "date_of_birth": metadata["profile_fields"].get("date_of_birth"),
                     "teams": [team.get("teamName") for team in identity.get("teamNameIds", [])]},
        "formats": result,
        **metadata,
    }
    if rejected:
        payload["rejected_formats"] = rejected
    stable = {key: value for key, value in payload.items() if key != "checked_at"}
    payload["fingerprint"] = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
    return payload


class CareerStatsProvider:
    def __init__(self, client: httpx.Client | None = None):
        self.client = client

    @staticmethod
    def profile_url(player_id: str, name: str) -> str:
        if not str(player_id).isdigit():
            raise ValueError("Invalid published player identifier")
        slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "player"
        return f"https://www.cricbuzz.com/profiles/{player_id}/{quote(slug)}"

    def fetch(self, player_id: str, name: str) -> dict:
        url = self.profile_url(player_id, name)
        if self.client is None:
            with httpx.Client(timeout=30, follow_redirects=True) as client:
                return CareerStatsProvider(client).fetch(player_id, name)
        else:
            response = self.client.get(url)
        response.raise_for_status()
        try:
            return parse_profile(response.text, player_id, url, allow_partial=True)
        except MissingCareerIdentity:
            # A few retired profiles have complete tables but no biography block.
            # Bind them to the same site's public search ID instead of inventing
            # metadata or accepting a URL slug as proof of identity.
            search = self.client.get("https://www.cricbuzz.com/api/player-search/" + quote(name))
            search.raise_for_status()
            hint = next((row for row in search.json().get("player", []) if str(row.get("id")) == str(player_id)), None)
            return parse_profile(response.text, player_id, url, identity_hint=hint, allow_partial=True)
