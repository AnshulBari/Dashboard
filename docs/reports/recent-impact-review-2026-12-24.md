# Recent Impact: evidence-aligned form review — 24 December 2026

This is a narrow review of `scorecard-impact-v2` for the rolling 18-month
leaderboard. Career v4 and one-edition IPL season v2 are outside the change.
No named-player target, desired score distribution or new allrounder/volume
coefficient was used to select the correction.

## Confirmed problem

V2 combines an 18-month score with an independently confidence-discounted
90-day score. The shorter sample usually has less evidence. Consequently,
identical or improved performance can lower the final rating merely because
the same performance occurred in fewer recent innings.

For a synthetic ODI batter with 30 innings, 1,500 runs, 1,500 balls and no not
outs, the 18-month base is 61.65. Three recent innings with the identical rates
(150 runs from 150 balls) yield a v2 final score of 56.10. Three better recent
innings (225 runs from 135 balls) still yield only 56.76. Those are evidence
penalties masquerading as evidence of a deterioration in form.

Separately recalibrating benchmarks from the 90-day cohort can also change the
interpretation of identical rates. Missing recent opportunities in a secondary
discipline can remove an existing allrounder bonus in the recent slice.

## Recommended correction: Recent Impact v3

Retain the complete 18-month scoring calculation: metric weights, fixed format
anchors and bounded cohort calibration, effective-innings references, prior 6,
eligibility floors and existing stronger-skill protection/allrounder bonus.

For each available discipline `j`, define:

```text
Q18_j = raw weighted metric quality over 18 months
Q90_j = raw weighted metric quality over 90 days
c18_j = effective_innings_18 / (effective_innings_18 + 6)
c90_j = effective_innings_90 / (effective_innings_90 + 6)
D18_j = existing confidence-adjusted 18-month discipline score

T_j = D18_j + c18_j * c90_j * (Q90_j - Q18_j)
```

Both raw qualities use the **same 18-month format/cohort benchmarks**. If the
90-day discipline does not meet the existing evidence floor, `T_j = D18_j`.
The shorter slice cannot invent a discipline absent from the 18-month scope.

The projection approximately equals `c18 * ((1-c90)*Q18 + c90*Q90)`, apart from
the established publication rounding. Thus it uses established period evidence
once, while recent evidence controls the size of the quality adjustment.

Combine the projected disciplines with the existing v2 skill-combination rule:

```text
C(P, S) = P + 0.15 * S * (100 - P) / 100
P = stronger available discipline; S = weaker, or zero if absent

F18      = C(D18_bat, D18_bowl)
Fproject = C(T_bat, T_bowl)
Final    = F18 + 0.15 * (Fproject - F18)
```

This is mathematically the familiar 85:15 blend, but `Fproject` is an
evidence-aligned form projection rather than a separately penalized 90-day
rating. It should be described as such in API details and documentation.

Use the same three-decimal combination rounding as the base calculation. The
subtraction form of the final expression preserves exact neutrality when the
projection equals the base; multiplying by 0.85 and 0.15 separately can create
a one-hundredth display discrepancy at floating-point rounding ties.

## Retained properties and boundaries

- With the same raw performance, recent form leaves the base unchanged.
- If every observed recent discipline's raw quality is at least its full-period
  quality, the adjustment cannot be negative. Smaller recent samples reduce the
  adjustment's magnitude, not reverse its sign.
- Missing recent batting/bowling opportunities preserve that discipline's base.
- Poor observed recent quality can still reduce the score.
- The existing zero-wicket raw bowling cap of 20 remains in both quality views.
- Effective-innings exposure still limits brief cameos and part-time spells.
- The combination rule is nondecreasing in each discipline and protects the
  stronger skill. There is no role-label-dependent bonus or new specialist floor.
- Since both combined scope values are bounded by 0–100, the final change from
  recent form is bounded by 15 points in either direction.
- Career v4 and IPL season v2 calculations must remain unchanged.

The claim about improved quality holds relative to the same period base and
benchmarks. It is not a claim that changing rates and exposure simultaneously
must always improve a score: less evidence can legitimately reduce confidence
or the size of a positive adjustment.

## Synthetic checks

| Case | 18-month base | V2 final | Projected final |
| --- | ---: | ---: | ---: |
| Identical rates, three recent innings | 61.65 | 56.10 | 61.65 |
| Better batting rates, three recent innings | 61.65 | 56.76 | 62.20 |
| Weaker batting rates | 61.65 | 53.59 | 59.56 |
| No eligible recent sample | 61.65 | 61.65 | 61.65 |
| Same batting; no recent secondary bowling opportunity | 64.96 | 58.92 | 64.96 |
| Recent zero-wicket bowling with zero runs conceded | 57.56 | 49.92 | 55.51 |
| Better bowling rates, three recent innings | 57.56 | 53.01 | 58.08 |

A deterministic randomized check generated 20,000 valid subset examples across
Test, ODI, T20I and T20, using seed `310024`. Of those, 19,285 had an eligible
base, 6,167 met the good-recent-quality invariant, and 2,140 had no eligible
recent form. There were zero violations of bounds, neutral absence or the
good-quality nonpenalty invariant. The largest observed absolute adjustment was
7.827 points; the analytical bound remains 15.

## Actual-population replay

The replay read the live database in a repeatable-read, read-only transaction.
It evaluated 2,724 observed international player-format rows for 24 December
2026. The committed v2 implementation was loaded independently of working-tree
changes. No database rows, queues, production scores or legacy statistics were
written by this review.

These figures count rated players with at least three matches; they are not
the directory's total including null-rated players. The underlying live catalog
can change after this dated observation.

| Measure | V2, old membership | Projection, old membership | V2, actual-window membership | Projection, actual-window membership |
| --- | ---: | ---: | ---: | ---: |
| Rated players | 409 | 409 | 402 | 402 |
| Mean | 35.714 | 36.618 | 35.852 | 36.772 |
| Median | 36.870 | 37.410 | 37.205 | 37.530 |
| 90th percentile | 49.322 | 51.048 | 49.364 | 51.156 |
| 99th percentile | 56.664 | 57.720 | 56.757 | 57.774 |
| Maximum | 61.31 | 64.01 | 61.31 | 64.01 |
| At least 80 / 90 / 95 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |

On the fixed old membership cohort, the mean change is +0.904, ranging from
−0.07 to +6.01. On the corrected actual-window cohort it is +0.920, ranging
from −0.08 to +6.02. Both comparisons have 191 increases and eight decreases;
the remainder are unchanged at published precision. Rank Spearman correlation
is 0.9941 and 0.9939 respectively, with three top-ten replacements in each case.

Across 85 Full Member format rows whose observed recent raw discipline
qualities are all no worse than their full-period qualities, v2 applies a
negative form adjustment in 84 cases. The projection applies none.

The membership correction is separate from the scoring correction. Using the
actual latest national team represented in the observed window removes nine
format rows across eight people from the Full Member cohort: UAE 2, USA 2,
Portugal 1, Singapore 1, Samoa 1, Indonesia 1 and Scotland 1. One affected person
retains another qualifying format, so the rated-player count changes by seven.
The cohort benchmarks are rebuilt after that correction. No score change is
attributed solely to a model change when membership also changed.

## Remaining limitations

The review does not establish statistically optimal reference levels, metric
weights, the 15% form coefficient or the existing allrounder coefficient.
Those remain calibration choices. No new lifetime-volume component is added to
the finite-window performance metric, and no score targets are assigned to
famous players.

The population has no 80+ scores in this observation. That is a property to
disclose and investigate, not a reason to inflate the scale to match Career
Impact's separate interpretation bands. Recent ratings still depend on available
scorecards and exclude pressure, opposition, unrecorded fielding and era
adjustments. No independent inactivity decay is introduced; absent recent form
retains the 18-month base until matches age out of the existing calendar window.
