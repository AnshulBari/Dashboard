"""Descriptive, identity-aware evaluation of career-rating hypotheses.

No desired percentile distribution or named-player target is optimized here.
Unknown/unrated records stay in denominators and are never converted to zero.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import math
from statistics import fmean, median, pstdev
from backend.utils.validation import FULL_MEMBER_TEAMS

SCOPES = ("International", "Test", "ODI", "T20I", "T20")


def quantile(values: list[float], probability: float) -> float | None:
    """Linear interpolation (R-7) including singleton and empty populations."""
    if not 0 <= probability <= 1:
        raise ValueError("Probability must be between zero and one")
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * probability
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _valid(value):
    return value is not None and not isinstance(value, bool) and math.isfinite(float(value))


def describe(records: list[dict], field="impact_score") -> dict:
    values = [float(row[field]) for row in records if _valid(row.get(field))]
    if any(not 0 <= value <= 100 for value in values):
        raise ValueError("A rating outside [0,100] cannot enter a distribution")
    exact = [float(row["score_unrounded"]) for row in records if _valid(row.get("score_unrounded"))]
    rounded_counts = Counter(round(value, 2) for value in values)
    rounded = lambda value: round(value, 4) if value is not None else None
    return {
        "total": len(records), "rated": len(values), "unrated": len(records) - len(values),
        "mean": rounded(fmean(values)) if values else None,
        "median": rounded(median(values)) if values else None,
        "standard_deviation_population": rounded(pstdev(values)) if values else None,
        "percentiles": {str(int(p * 100)): rounded(quantile(values, p)) for p in (.1, .25, .5, .75, .9, .99)},
        "minimum": min(values) if values else None, "maximum": max(values) if values else None,
        "at_least_80": sum(v >= 80 for v in values), "at_least_90": sum(v >= 90 for v in values),
        "at_least_95": sum(v >= 95 for v in values), "rounded_100": sum(round(v, 2) == 100 for v in values),
        "unrounded_exact_100": sum(v == 100 for v in exact),
        "rounded_tied_records": sum(count for count in rounded_counts.values() if count > 1),
        "histogram_width_5": {f"{start}-{start + 5}": sum(start <= v < start + 5 or (start == 95 and v == 100) for v in values)
                              for start in range(0, 100, 5)},
    }


def combine_scope(rows: list[dict], scope: str) -> list[dict]:
    """Mirror serving's innings-weighted format combination, never sum careers."""
    if scope not in SCOPES:
        raise ValueError("Unknown career scope")
    grouped = defaultdict(list)
    for row in rows:
        if (row["format"] != "T20" if scope == "International" else row["format"] == scope):
            grouped[row.get("audit_person_id", row["id"])].append(row)
    combined = []
    for person, formats in grouped.items():
        rated = [(row, max(int(row.get("batting_innings") or 0), int(row.get("bowling_innings") or 0)))
                 for row in formats if _valid(row.get("impact_score"))]
        weight = sum(n for _, n in rated)
        exact = sum(float(row.get("experiment_score_unrounded", row["impact_score"])) * n for row, n in rated) / weight if weight else None
        # Public international ratings weight already rounded format ratings.
        published = round(sum(float(row["impact_score"]) * n for row, n in rated) / weight, 2) if weight else None
        provisional = [bool(row.get("impact_details", {}).get("provisional", True)) for row, _ in rated]
        known_dates = [str(row["audit_source_last_match_date"]) for row in formats if row.get("audit_source_last_match_date")]
        last_date = max(known_dates) if known_dates else None
        year = int(last_date[:4]) if last_date else None
        end_cohort = "unknown" if year is None else "before_2000" if year < 2000 else f"{year // 10 * 10}-{year // 10 * 10 + 9}"
        missing = sorted({field for row in formats for field in row.get("audit_missing_core_fields", [])})
        primary_weights = Counter()
        support = 0.0
        skill_eligibility = {"batting": False, "bowling": False}
        primary_quality = primary_contribution = 0.0
        for row, n in rated:
            details = row.get("impact_details", {})
            skill = details.get("primary_discipline")
            primary_weights[skill or "unknown"] += n
            sustained = details.get("sustained", {})
            primary = sustained.get(skill) or {}
            primary_quality += float(primary.get("quality_score", 0)) * n
            primary_contribution += float(primary.get("contribution_score", 0)) * n
            support += float(sustained.get("support_bonus", 0)) * n
            for key in skill_eligibility:
                skill_eligibility[key] |= sustained.get(key) is not None
        full = all(row.get("audit_full_career", False) for row in formats)
        first = formats[0]
        countries = {str(row.get("source_country") or row.get("national_team") or row.get("country") or "") for row in formats} - {""}
        comparison_cohort = "Full Member" if countries.intersection(FULL_MEMBER_TEAMS) else "Associate/other" if countries else "Unknown"
        combined.append({
            "person_id": person, "id": first["id"], "name": first.get("audit_source_name") or first.get("name"),
            "scope": scope, "impact_score": published, "score_unrounded": exact,
            "role": first.get("audit_role_group", "unknown"), "verified": full,
            "comparison_cohort": comparison_cohort,
            "coverage": "verified_core_complete" if full and not missing else "verified_core_incomplete" if full else "partial_catalog",
            "missing_core_fields": missing, "provisional": all(provisional) if provisional else None,
            "mixed_provisional_formats": bool(provisional and any(provisional) and not all(provisional)),
            "last_source_match_date": last_date, "last_match_cohort": end_cohort,
            "career_debut_era": "unknown", "rated_formats": len(rated), "observed_formats": len(formats),
            "dual_discipline_eligible": all(skill_eligibility.values()),
            "primary_discipline": primary_weights.most_common(1)[0][0] if primary_weights else None,
            "primary_quality": primary_quality / weight if weight else None,
            "primary_contribution": primary_contribution / weight if weight else None,
            "support_bonus": support / weight if weight else None,
            "external_benchmark": bool(first.get("audit_external_benchmark")),
        })
    return sorted(combined, key=lambda row: row["person_id"])


def summarize(rows: list[dict]) -> dict:
    result = {}
    for scope in SCOPES:
        people = combine_scope(rows, scope)
        result[scope] = {
            "all_catalog": describe(people),
            "verified": describe([r for r in people if r["verified"]]),
            "by_role": {role: describe([r for r in people if r["role"] == role and r["verified"]])
                        for role in ("batting", "bowling", "allrounder", "unknown")},
            "by_coverage": {coverage: describe([r for r in people if r["coverage"] == coverage])
                            for coverage in sorted({r["coverage"] for r in people})},
            "by_comparison_cohort": {cohort: describe([r for r in people if r["comparison_cohort"] == cohort and r["verified"]])
                                     for cohort in ("Full Member", "Associate/other", "Unknown")},
            "by_last_match_cohort": {era: describe([r for r in people if r["last_match_cohort"] == era and r["verified"]])
                                     for era in sorted({r["last_match_cohort"] for r in people})},
            "by_rating_status": {label: describe([r for r in people if r["verified"] and r["provisional"] is value])
                                 for label, value in (("provisional", True), ("established", False), ("unrated", None))},
            "role_primary_cross_tab": {role: dict(Counter(r["primary_discipline"] or "unrated" for r in people if r["role"] == role and r["verified"]))
                                       for role in ("batting", "bowling", "allrounder", "unknown")},
            "missing_input_records": sum(bool(r["missing_core_fields"]) for r in people),
            "career_debut_era_available": 0,
        }
    return result


def compare_scores(baseline: list[dict], candidate: list[dict]) -> dict:
    output = {}
    for scope in SCOPES:
        old = {r["person_id"]: r for r in combine_scope(baseline, scope)}
        new = {r["person_id"]: r for r in combine_scope(candidate, scope)}
        def ranks(people):
            ordered = sorted([r for r in people.values() if r["verified"] and r["impact_score"] is not None], key=lambda r: -r["impact_score"])
            result, rank, previous = {}, 0, None
            for position, row in enumerate(ordered, 1):
                if row["impact_score"] != previous:
                    rank, previous = position, row["impact_score"]
                result[row["person_id"]] = rank
            return result
        old_ranks, new_ranks = ranks(old), ranks(new)
        paired, by_role = [], defaultdict(list)
        newly_rated = lost = 0
        for pid in old.keys() & new.keys():
            a, b = old[pid], new[pid]
            if not a["verified"] or not b["verified"]:
                continue
            if a["impact_score"] is None or b["impact_score"] is None:
                newly_rated += a["impact_score"] is None and b["impact_score"] is not None
                lost += a["impact_score"] is not None and b["impact_score"] is None
                continue
            delta = round(b["impact_score"] - a["impact_score"], 4)
            item = {"person_id": pid, "name": b["name"], "before": a["impact_score"], "after": b["impact_score"], "delta": delta,
                    "rank_before": old_ranks[pid], "rank_after": new_ranks[pid], "rank_gain": old_ranks[pid] - new_ranks[pid]}
            paired.append(item); by_role[b["role"]].append(delta)
        output[scope] = {"paired_verified": len(paired), "newly_rated": newly_rated, "lost_ratings": lost,
            "mean_delta": round(fmean(r["delta"] for r in paired), 4) if paired else None,
            "median_absolute_rank_change": median(abs(r["rank_gain"]) for r in paired) if paired else None,
            "maximum_increase": max((r["delta"] for r in paired), default=None),
            "maximum_decrease": min((r["delta"] for r in paired), default=None),
            "by_role_mean_delta": {role: round(fmean(values), 4) for role, values in sorted(by_role.items())},
            "largest_increases": sorted(paired, key=lambda r: (-r["delta"], r["person_id"]))[:10],
            "largest_decreases": sorted(paired, key=lambda r: (r["delta"], r["person_id"]))[:10]}
    return output
