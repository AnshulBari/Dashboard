# Career Impact: structural review and phased validation

This review concerns career v3 in `backend/services/player_impact.py`. It does
not change production formulas. Candidate parameters below are experimental
scenarios, not statistically established optima or target scores for famous
players. The intended construct is sustained cricketing greatness, with
independent recognition of a substantive second discipline.

## What changes, what needs evidence, and what stays

| Category | Finding | Treatment |
| --- | --- | --- |
| Structural defect | The secondary contribution changes abruptly when the primary skill switches. Improving a skill can lower the final score. | Replace the direction-dependent bonus with a continuous, symmetric skill interaction. |
| Structural defect | A provisional discipline becoming primary can activate the final 79.9 cap and lower an otherwise higher rating. | Remove primary-identity-dependent eligibility logic. Test the skill-switch boundary explicitly. |
| Structural defect | Removing the provisional cap at 30 effective innings can create a score jump. | Evaluate continuous evidence treatment; keep status labels distinct from numeric score calculation. |
| Construct/calibration | The current bonus necessarily gives very limited recognition to excellent dual skills. | Evaluate bounded Model C candidates; decide the intended recognition from representative careers and anonymous scenarios. |
| Calibration | 80:20 quality/contribution, output scales, logistic slope, reference rates, prior 12 and evidence thresholds are design choices. | Change one family at a time and publish sensitivity reports. Retain 80:20 and current scales initially. |
| Representation | Bowling average, strike rate and economy are algebraically dependent; batting average and runs per innings are correlated. | Explain effective weights and test tradeoffs rather than treating each as independent evidence. |
| Missing features/data | Era/opposition/context adjustment, fielding and wicketkeeping value, uncertainty beyond summary exposure, and some older delivery totals are absent. | Report these limits. Do not invent adjustments from unavailable data. |
| Keep | Format-local evaluation, strongest-discipline protection, career/recent/season separation, fixed career anchors, missing-not-zero handling and sourced coverage. | Regression gates; a methodological release must preserve these properties. |

Under-recognition of allrounders is a construct decision as well as calibration,
rather than an arithmetic error. With the current formula and `S <= P`, the
maximum bonus at `P = 90` is only 1.35, even when secondary contribution is 100.
No change to the output scales can remove that ceiling by itself.

## Two concrete skill-switch defects

Here `D` is the discipline score after its existing evidence cap, and `V` is
contribution. These are component-level counterexamples, not player claims.

**Contribution switch:** batting `D = 80, V = 20`; bowling
`D = 79.999, V = 100`. Career v3 gives approximately 82.39997. Improve bowling
only to 80.001: bowling becomes primary, batting contribution becomes the bonus
gate, and the result drops to approximately 80.480976. Equal-score ties can also
depend on the implementation's batting-first order.

**Provisional-primary switch:** established batting `D = 79.5, V = 80` and
provisional bowling `D = 79.4, V = 70` produce approximately 81.209085. Improve
bowling to 79.6 while it remains provisional: it becomes primary and the final
cap reduces the score to 79.9. The rating falls despite an improved discipline.

The separate 30-innings discontinuity occurs when an uncapped discipline score
exceeds 79.9. It does not imply that every player experiences a jump at 30.

## A bounded, symmetric Model C candidate

Let `D_b, D_w` be the evidence-adjusted batting and bowling scores, and let
`Q_i, V_i` be each discipline's quality and contribution. Define
`P = max(D_b, D_w)`, `S = min(D_b, D_w)` and skill gates `g_i` in `[0, 1]`.
The combined gate must be symmetric in the complete discipline records, rather
than selected by whichever score currently happens to be secondary.

Possible gate families for sensitivity testing are:

```
g_i = (Q_i / 100)^a * (V_i / 100)^b
G   = min(g_b, g_w)                 # continuous; conservative weakest gate

or

g_i = smoothstep((Q_i - q0) / (q1 - q0)) * (V_i / 100)^b
G   = g_b * g_w                     # smooth; requires evidence in both skills

smoothstep(x) = 0                        if x <= 0
               3*x*x - 2*x*x*x           if 0 < x < 1
               1                        if x >= 1
```

Initial experiment ranges may include `a,b in {1,2}`, quality windows such as
`(q0,q1) = (40,75), (50,80), (55,80)`, and `lambda in {0.05,0.10,0.15}`.
These ranges expose sensitivity; they are not recommendations. A quality floor
can eliminate credit for useful but below-reference part-time bowling, so that
tradeoff must be visible in the report.

Use the following bounded compression of an adaptive bonus:

```
H = 100 - P
A = lambda * S * G
F = P + H * (1 - exp(-A / H))      if H > 0
F = 100                           if H = 0
```

For nonnegative `lambda`, this gives `P <= F <= 100`, and `F = P` when the
secondary skill or gate is zero. For `H > 0`, holding `A` fixed,
`dF/dP = exp(-A/H) * (1 + A/H) > 0`; holding `P` fixed,
`dF/dA = exp(-A/H) > 0`. Continuous, nondecreasing discipline scores and a
continuous symmetric gate therefore remove the primary-switch defects.
Swapping already calibrated batting/bowling records leaves the combination
unchanged; their format-specific reference rates still differ intentionally.

Upper-tail compression needs inspection: with `G = 1` and `lambda = 0.10`,
90/90 gives about 95.93, 95/95 gives 99.25, and 99/99 rounds to 100. Publish
both unrounded and displayed-score ties; do not hide saturation by rounding.

Strongest-skill protection means preserving the selected primary discipline
score. It does not promise that every old v3 bonus or total remains unchanged.

## Continuous evidence and missing metrics

Keep batting and bowling exposure calculations separate. One candidate replaces
the hard numerical cap with a continuous transition before the skills combine:

```
e_i = smoothstep((n_eff_i - n0_i) / (n1_i - n0_i))
D_i* = min(D_i, 79.9) + e_i * max(D_i - 79.9, 0)
```

This removes a jump at the transition endpoints. The transition widths and any
discipline-specific values require simulation. A provisional badge can remain
an explicit evidence classification; it should not trigger a different final
score formula merely because that discipline becomes primary. The factor
`n_eff/(n_eff+12)` is a heuristic evidence weight, not a measured confidence
interval or a probability of cricketing greatness.

Missing-data treatment is a separate experiment. Reweighting available quality
metrics and multiplying confidence by their original weight coverage is not
automatically conservative. If true balls faced are low, replacing unknown
balls with innings can increase estimated exposure despite the coverage penalty.
Omitting a below-reference strike rate can also improve the remaining quality
estimate. Any such candidate must disclose `missing_metrics`,
`metric_weight_coverage` and `exposure_assumption = innings_only`; it must not
call an assumed exposure measured effective innings.

Mask balls and other metrics in complete records and compare the resulting
changes by role and career cohort before release. Coverage uncertainty and
sample uncertainty need separate flags. Keep unavailable statistics unknown.

## Dependent metrics and calibration checks

For bowling average `A`, balls per wicket `B` and economy `E`,
`E = 6*A/B`. The geometric quality combination therefore reduces to
`q = C * A^(-(w_A+w_E)) * B^(w_E-w_B)`. Current ODI weights imply
`A^-0.75 * B^0.05`; T20(I) weights imply `A^-0.75 * B^0.10`.
At fixed wickets and runs conceded, more balls improve economy but worsen
strike rate, and the current net weighting rewards that tradeoff. This is not
three independent observations. Report the implied tradeoff before choosing
weights. ODI reference average 34 and strike rate 34 imply economy 6.0, rather
than the economy anchor 5.2; the anchors are separate design references, not one
attainable reference player's figures.

For output `x` and scale `s`, contribution reaches 63.2 at `x=s`, 86.5 at `2s`
and 95.0 at `3s`. Report these saturation positions against retired and active
output distributions by format and discipline. Equal batting/bowling output
percentiles are diagnostics, not an instruction to force identical ratings.
Keep 80:20 as the control and compare 85:15, 75:25 and 90:10 separately from
changes to scales and allrounder recognition.

## Phases and release gates

1. **Frozen baseline:** record source revision, model version, unique career
   owners, coverage exclusions and a reproducible v3 report. Count canonical
   owners rather than duplicate catalog aliases.
2. **Audit and simulations:** show mean, median, population standard deviation,
   p10/p25/p50/p75/p90/p99, 80+/90+/95+, unrated/provisional counts and rounded
   ties. Cross-tab role metadata with observed two-skill participation; do not
   define genuine allrounders solely from the candidate rating being judged.
3. **Shadow candidate:** run independent parameter scenarios over the same
   verified records. Report distributions, score/rank changes, skill bonuses,
   coverage effects and every named benchmark. Treat Wasim Akram once as a
   bowling benchmark with secondary batting. No player-specific floors or
   special-case coefficients.
4. **Validation:** require finite bounded outputs, specialist protection,
   skill-record symmetry, monotonic improvements at fixed exposure, continuity
   at skill switches/evidence transitions, correct zero/missing distinctions,
   filter/order invariance and unchanged recent/season calculations. Improving
   all relevant rates differs from trading strike rate against economy.
5. **Versioned rollout:** promote only the documented candidate that passes the
   structural and population checks. Update explanations and model-versioned
   cache keys together, verify all rating consumers, retain baseline reports,
   and keep a tested switch back to v3. A desired count above 90 is not a gate.

Use the user's whole historical benchmark group as diagnostics rather than
optimization targets. Include wicketkeepers, finishers, part-time contributors,
short careers and anonymous synthetic cases. The current summaries lack career
debut dates in their serving schema: label date buckets as last-appearance
cohorts, not true career eras. Do not use the old post-2000 catalog's first
appearance as a historical player's debut. Report unknown dates and missing
balls/unrated rates in each cohort so incomplete older records do not disappear
from the fairness assessment.
