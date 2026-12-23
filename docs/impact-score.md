# Crease Impact: career v3 and period v2

Impact is a project-defined 0-100 rating, not an ICC rating. Its scope is explicit:
**career**, **last 18 months**, or **one IPL season**. Career v3 changes only career
ratings; recent and season v2 calculations remain unchanged.

## Career Impact v3

The former model multiplied quality by sample confidence, then blended 85% career
with 15% recent performance. It compressed established careers into the 50s-70s,
rewarded career volume only indirectly, and could let a small recent sample lower
a career rating despite better observed rates. Career v3 uses career evidence
alone. Retirement or recent form cannot change an unchanged career record.

### Performance quality: 80%

Evaluate batting and bowling independently within each format. Higher batting
average, runs per innings and strike rate are better. Lower bowling average,
balls per wicket and economy are better. Wickets per innings no longer dominates
career bowling quality, because bowling opportunity varies substantially.

Fixed reference points are explicit design choices, not official or era-adjusted
population averages:

| Format | Bat avg | Runs/inn | Bat SR | Bowl avg | Balls/wkt | Economy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Test | 36 | 32 | 52 | 31 | 58 | 3.2 |
| ODI | 35 | 30 | 88 | 34 | 34 | 5.2 |
| T20I | 27 | 23 | 132 | 26 | 20 | 7.8 |
| T20 | 29 | 25 | 138 | 27 | 20 | 8.2 |

| Format | Bat avg / runs per inn / SR weights | Bowl avg / balls per wkt / economy weights |
| --- | --- | --- |
| Test | 65 / 25 / 10% | 50 / 40 / 10% |
| ODI | 45 / 25 / 30% | 45 / 25 / 30% |
| T20I and T20 | 25 / 25 / 50% | 40 / 25 / 35% |

Form a ratio for each measure: observed/reference for batting, reference/observed
for bowling. Ratios are bounded to 0.05-20 for numerical safety. Let `q` be their
weighted geometric mean:

```
raw_quality = 100 / (1 + exp(-(log(0.6 / 0.4) + 6 * log(q))))
confidence = effective_innings / (effective_innings + 12)
quality = 50 + confidence * (raw_quality - 50)
```

Reference-quality rates map to 60 before evidence adjustment; superior rates can
reach the 80s and 90s. This is a calibrated scale, not a percentile or probability
of winning. Uncertain quality shrinks toward neutral rather than multiplying an
entire established career toward zero.

Effective innings are the lesser of observed innings and balls divided by a
format/discipline exposure reference. Batting references: Test 35, ODI 22, T20(I)
12 balls. Bowling references: Test 60, ODI 30, T20(I) 18 balls. Cameos and part-time
spells therefore do not count as full evidence.

### Cumulative contribution: 20%

Productive longevity earns an explicit component from total career runs/wickets:

```
contribution = 100 * (1 - exp(-career_output / output_scale))
discipline_score = 0.8 * quality + 0.2 * contribution
```

| Format | Runs scale | Wickets scale |
| --- | ---: | ---: |
| Test | 5,000 | 150 |
| ODI | 5,000 | 100 |
| T20I | 2,000 | 60 |
| T20 | 2,500 | 75 |

A scale is the output where this component reaches 63.2, not a qualification
cutoff. Smooth saturation rewards accumulation without allowing longevity alone
to dominate sustained exceptional quality.

### Specialists, allrounders and eligibility

Use the stronger discipline, plus a substantive second-skill bonus:

```
bonus = 0.15 * secondary_score * (secondary_contribution / 100)
        * (100 - primary_score) / 100
career_impact = min(100, primary_score + bonus)
```

Tail-end batting never lowers a bowler's rating; occasional bowling never lowers
a batter's rating. The bonus needs secondary quality and earned secondary output.

Fewer than three innings with usable balls return no discipline rating. Bowling
also requires at least 30 balls. Zero career runs or wickets earn zero for that
discipline. Never-dismissed batting uses runs per innings as its finite average.
A primary discipline with fewer than 30 effective innings is provisional and its
final score is capped at 79.9: **80-89 denotes sustained elite contribution; 90+
is exceptional**, within the model's coverage and assumptions.

International impact combines observed format scores weighted by the greater of
batting or bowling innings in each format. Missing formats are not zero. Raw
rates are never mixed across formats. Fixed anchors mean roster additions,
country/search filters and pagination cannot change another career's rating.

## Recent and IPL season Impact v2

Recent totals use completed regulation scorecards from the same calendar date
18 months ago through today, inclusive. Live/future fixtures and super overs are
excluded. Actual Test innings count separately; match counts use distinct IDs.
The recent directory requires three matches in the window.

1. Score each format independently. Batting measures runs per innings, average
   and strike rate: Test 50/40/10%, ODI 50/30/20%, T20(I) 45/20/35%. Bowling uses
   wickets per innings, wickets per ball and economy: Test 55/35/10%, other
   formats 50/20/30%.
2. Compare each measure with the `BASELINES` format anchors. With enough evidence,
   20% of each benchmark uses a bounded cohort median. Full Members and associates
   are separate cohorts; filters apply after scoring.
3. Map a ratio with `100 * (1 - exp(-log(2.5) * ratio))`; invert economy.
4. Multiply by effective-innings confidence `n / (n + prior)`: prior 6 for recent,
   4 for season. Fewer than three innings or unusable balls give no score.
5. Use the stronger skill plus `0.15 * weaker * (100 - stronger) / 100`.
6. Recent Impact blends 85% of the 18-month score with 15% of the last 90 days
   when available. IPL season Impact uses that edition alone.
7. Combine observed formats with innings weights, as for Career Impact.

## Explanations, freshness and limits

The API returns model version, scope, format weights, discipline scores, rates,
benchmarks, confidence, quality/contribution components and provisional status in
`impact_details`. `/players/{id}/impact` explains the same career score as the
profile and search results. Platform ratings use the same discipline scores;
official ICC rankings remain separate.

Model-versioned URLs and browser snapshots prevent a methodology deployment from
reusing old scores. The 60-second population cache and public CDN policies remain.

Ratings use **verified full-career summaries** where available, including all
recorded years and opponents. Unverified player/formats retain explicitly labelled
partial catalog totals; they are never added to a full-career summary. Source
checks, coverage and missing metrics are returned by the API. Career Impact is
recalculated from the selected format totals; Recent Impact still uses the
separate observed match window. See [career data](full-career-data.md).

The model does not infer missing performances or measure unrecorded fielding,
pressure, opposition strength, match-winning causality or era effects.
Weights/reference points are design choices, not an externally validated
predictive rating.
