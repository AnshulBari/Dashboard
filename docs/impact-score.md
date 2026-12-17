# Impact Score v2

Crease impact is an explainable platform metric (0?100), not an ICC rating. Its
scope is always shown: **last 18 months**, **career**, or **one IPL season**.

## Correct period statistics

The recent API reads completed match scorecards with a match date from the same
calendar date 18 months ago through today, inclusive. It excludes live and future
fixtures and super overs. Each Test innings is counted once; match counts use
distinct match IDs. Not-outs come from scorecards, and average is runs divided by
dismissals (undefined if there are none). These figures no longer depend on the
age of `player_recent_stats` or `player_form`. A player needs three matches in the
window to enter the recent directory. Batting and bowling tabs sort period runs
and wickets before pagination, not a previously truncated impact leaderboard.

## Scoring

1. Evaluate each format separately. Batting measures runs per innings, average,
   and strike rate. Test weights are 50/40/10%, ODI 50/30/20%, T20(I) 45/20/35%.
   Bowling measures wickets per innings, wickets per ball, and economy: Test
   55/35/10%, other formats 50/20/30%.
2. Each measure is compared with explicit format benchmarks in
   `backend/services/player_impact.py`. Where at least five players have enough
   evidence, 20% of the benchmark uses a bounded cohort median. Full Members and
   associates are separate cohorts; filters and pagination never change scores.
3. Relative contribution maps smoothly to 0?100 using
   `100 * (1 - exp(-log(2.5) * ratio))`. Economy uses the inverse ratio.
4. Multiply by evidence confidence: effective innings / (effective innings +
   prior). Effective innings is capped by balls faced or bowled, so cameo spells
   and short innings cannot masquerade as full samples. Priors are 6 recent,
   12 career, 4 season innings. Fewer than three innings or unusable balls return
   no score. Zero-wicket bowling has a limited raw contribution.
5. Use the stronger discipline, plus a capped second-discipline bonus:
   `0.15 * weaker_score * (100 - stronger_score) / 100`. Bowling does not reduce
   a specialist batter's score, nor does tail-end batting reduce a bowler's score.
6. Recent impact blends 85% 18-month performance and 15% last 90-day performance
   when the latter has sufficient data. Career impact blends 85% career and
   15% last 18-month performance. If the recent slice lacks evidence, use 100% of
   the base scope. IPL season impact uses that edition alone.
7. International impact combines per-format scores weighted by the greater of
   batting or bowling innings in each format. It never combines raw strike rates
   or economy rates across formats to calculate impact.

The API returns model version, per-format weights, discipline components,
benchmarks, confidence, and context in `impact_details`; `/players/{id}/impact`
explains the same career score served by the profile. Dashboard summary and
platform ranking APIs use this model too. Official ICC rankings remain separate.

## Freshness and limits

The API caches a population for at most 60 seconds in a bounded per-process cache;
public CDN policies still apply. A fresh request recalculates the date window, so
expired matches age out even without an ingestion job. New completed imports
enter through their scorecards and maintained career aggregates.

This model measures catalog contribution and efficiency. It does not invent
pressure, opposition-strength, fielding or match-winning values where supporting
data is absent. Historical coverage can be incomplete; career totals and impact
must be interpreted with the existing data-coverage notice. Model weights and
benchmarks are design choices, not an externally validated predictive rating.
