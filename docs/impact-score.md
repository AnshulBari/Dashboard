# Crease Impact: career v4, recent v3 and IPL season v2

Impact is a project-defined 0-100 rating, not an ICC rating. Its scope is explicit:
**career**, **last 18 months**, or **one IPL season**. Career v4 is independent of
the confidence-aligned Recent Impact v3 correction; IPL season remains v2.

## Career Impact v4

Career Impact approximates sustained cricketing greatness from recorded batting
and bowling quality, productive longevity and genuine dual-skill contribution.
It does not measure complete cricketing value: keeping, fielding, pressure,
opposition and era adjustments are absent. It never reads a player's name or
role label to award a bonus. Retirement or recent form cannot change an
unchanged career record.

V4 preserves v3's fixed references, 80:20 quality/contribution ratio, output
scales and prior 12. It replaces the direction-dependent support bonus and hard
30-innings score cap after a [structural audit](impact-method-review.md) and
[44-scenario population replay](reports/impact-calibration-2026-12-24.md).
These parameters are transparent design choices, not statistically proven optima.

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

### Smooth evidence and discipline scores

Define a continuous gate with zero endpoint slopes:

```
t = clip((x - low) / (high - low), 0, 1)
smoothstep(x; low, high) = t*t*(3 - 2*t)
E_skill = smoothstep(effective_innings; 15, 60)
ceiling_skill = 79.9 + 20.1 * E_skill
D_skill = min(0.8*Q_skill + 0.2*V_skill, ceiling_skill)
```

Both disciplines currently use the same 15-60 progression; separate windows and
priors were simulated but not adopted without evidence for a better calibration.
The `effective_innings < 30` provisional badge remains a disclosure only: it
cannot switch on an abrupt final-score cap. Limited/developing/established
evidence progression is returned separately. A high provisional score is an
estimate, not a claim of established career greatness.

Fewer than three innings with usable balls return no discipline rating. Bowling
also requires at least 30 balls. Zero career runs or wickets earn zero in that
discipline. Never-dismissed batting uses runs per innings as its finite average.
Missing required exposure or conceded counts stay unknown; they do not become
zero. Partial-metric reweighting remains experimental: masking a weak observed
metric can improve a score, so it is not a conservative repair.

### Symmetric adaptive allrounder recognition: Model C

For two available discipline scores, define:

```
P = max(D_bat, D_bowl)
S = min(D_bat, D_bowl)
H = 100 - P
gQ = smoothstep(min(Q_bat, Q_bowl); 30, 70)
gV = smoothstep(min(V_bat, V_bowl); 20, 60)
gE = min(E_bat, E_bowl)
A = 0.12 * S * gQ * gV * gE
F = P + H * (1 - exp(-A/H))       # H > 0
F = 100                          # P = 100
```

With just one usable discipline, `F = D_skill`. A zero or unsupported second
skill earns no bonus. Genuine dual-skill recognition grows with both skills'
quality, cumulative contribution and evidence. The quality gate starts below
the reference-quality value of 60 because a useful second discipline need not
match a specialist reference; the contribution/evidence gates still require
substantive work. No player-specific floor or famous-player target is used.

The construction is symmetric, continuous, bounded and nondecreasing in the
component inputs. It cannot lower the stronger discipline and does not jump
when the identity of that discipline changes. The exponential headroom mapping
limits saturation without a second primary-dependent cap. Two comparable
excellent disciplines can earn several additional points, while poor or
occasional secondary work earns little or none. Full-precision components are
used internally; published ratings round to two decimals.

International impact combines observed format scores with weights proportional
to the greater of batting or bowling innings in each format. Missing formats
are not zero; IPL is excluded from International. Raw rates are not mixed across
formats. Fixed references keep ratings independent of roster additions, search,
pagination and role labels.

### Interpretation and retained limitations

- Below 60 can reflect quality, contribution or limited evidence; it does **not**
  prove below-reference performance quality alone.
- 60-79 describes stronger combined contribution within this model.
- Established 80-89 indicates sustained elite contribution; 90+ is exceptional
  on this scale. Provisional ratings remain estimates at any numeric level.
- These are not percentiles, ICC rankings, probabilities of winning, or
  opposition-adjusted comparisons. Associate and Full Member careers are not
  context-equivalent merely because their numbers match.

Bowling average `R/W`, strike rate `L/W` and economy `6R/L` are algebraically
dependent. Their weights encode a tradeoff, not three independent observations.
The audit documents the implied ODI/T20 economy/strike-rate preference. It is
retained for this release rather than silently recalibrated without outcomes.

### Frozen v3 and rollback

V3 remains available through `score_career_v3_population` for exact replay. Its
support term was `0.15*S*(V_secondary/100)*(100-P)/100` and it capped a provisional
primary's final rating at 79.9. Switching which skill was primary could lower a
score despite better performance; both discontinuities are covered by tests.

The default is `career-impact-v4`. To roll back, set **both** backend
`CREASE_CAREER_IMPACT_MODEL=v3` and frontend build
`VITE_CAREER_IMPACT_MODEL=v3`, then deploy together. The backend population cache
includes model version, and browser/CDN URLs and persisted snapshots use the
same version. Set both back to `v4` (or remove both) to restore v4. Career totals
are not rewritten by a methodology switch. Career model flags do not change the
independently configured Recent Impact model. IPL remains `scorecard-impact-v2`.

## Recent Impact v3 and IPL season Impact v2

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
6. Recent Impact compares last-90-day raw quality with 18-month raw quality using
   the same 18-month benchmarks. It projects quality changes at full-period
   confidence, gated by recent evidence, before applying a 15% form adjustment.
   A smaller recent sample alone no longer reduces the score. IPL season Impact
   uses that edition alone, with no recent adjustment.
7. Combine observed formats with innings weights, as for Career Impact.

For each discipline, with raw weighted quality `Q`, effective-innings confidence
`c = n/(n+6)` and `D18 = c18*Q18`:

```
T = D18 + c18*c90*(Q90-Q18)
T = D18                         # no eligible recent evidence for this skill
F18 = combine(D18_bat, D18_bowl)
Fprojected = combine(T_bat, T_bowl)
RecentImpact = F18 + 0.15*(Fprojected-F18)
```

`combine(P,S) = P + 0.15*S*(100-P)/100` uses the stronger and weaker skill.
Both windows use the same format benchmark; recent evidence controls the size
of a quality change rather than replacing full-period confidence with a smaller
sample. Missing recent secondary-skill opportunities retain the existing skill.
The stable delta form avoids decimal rounding drift for unchanged quality.
The last 90 days remain inside the 18-month window; there is no continuous
recency decay or automatic inactivity penalty.

Set backend `CREASE_RECENT_IMPACT_MODEL=v2` and frontend
`VITE_RECENT_IMPACT_MODEL=v2` together to restore the frozen recent v2 calculation.
Defaults are `v3` / `recent-impact-v3`. Recent-model changes have their own CDN
parameter and browser-cache version, independent of Career Impact. The
[paired review](reports/recent-impact-review-2026-12-24.md) records the narrow
correction, randomized checks, real-population sensitivity and remaining limits.

Recent Full Member eligibility follows national teams actually represented in
the selected window, rather than lifetime affiliations. This cannot relabel
Portugal's performances as Australia's, even if an old profile has both teams.

## Qualification for player rate leaderboards

Rates require at least five relevant innings plus the following output within
the selected 18-month, career or IPL-season scope. These are explicit Crease
product rules, not ICC qualification standards.

| Scope | Batting average / SR: runs | Bowling average / SR: wickets | Economy: balls bowled |
| --- | ---: | ---: | ---: |
| International | 1,000 | 20 | 300 |
| Test | 500 | 20 | 300 |
| ODI | 500 | 15 | 180 |
| T20I | 250 | 10 | 120 |
| IPL | 300 | 10 | 120 |

Each rate also requires its own valid numerator/denominator. An unknown balls
count does not invalidate a known bowling average; unknown wickets do not
invalidate a recorded economy. Bowling rates sort lower first; batting rates
sort higher first. Qualification applies before totals and pagination and
does not alter Impact or raw runs/wickets leaderboards. The response and UI
state the active rule. Cards show the selected discipline's statistics.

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
