# Career Impact phased rollout — 24 December 2026

The subsequent [catalog enrichment milestone](career-catalog-enrichment.md)
adds reviewed identities, roles and published career dates while retaining v4.
The diagnostic counts and historical controls below describe the earlier frozen
snapshot; they are not a claim that later catalog coverage remains unchanged.

The user authorized automatic rollout **after validation**. This release changes
career scoring only; recent/season v2, historical totals and official ICC ratings
are outside the methodology change.

## Phase 1 — freeze and diagnose

The [v3 review](impact-method-review.md) separates structural defects,
calibration choices, missing features and preserved properties. The actual
database snapshot has 5,628 people and 8,770 format records after collapsing 12
duplicate owners and 23 overlapping format records. Verified records and partial
catalog records are reported separately. There are no held conflicting provider
components in this snapshot.

The primary-switch contribution gate and primary-dependent provisional cap can
lower a rating when a skill improves. The threshold at 30 effective innings can
also create a numeric jump. These are structural issues, rather than reasons to
raise famous players' scores individually.

Population moments, percentiles, upper-tail counts, role/format/coverage splits,
provisional status, last-source-appearance cohorts, contribution saturation and
score/rank sensitivity are in the [calibration report](reports/impact-calibration-2026-12-24.md).
Raw role metadata is not validated allrounder ground truth. True career-debut
eras are not stored and are explicitly unavailable; catalog first appearances
are not substituted for them.

## Phase 2 — simulate independently

Forty-four predefined scenarios compare 80:20 with 85:15, 75:25 and 90:10;
contribution-scale multipliers globally and separately for every format/skill;
support strength/quality gates; continuous evidence and separate discipline
windows/priors; and experimental missing-metric treatment. All use the same
frozen facts. There is no named-player objective or target score distribution.

The requested group contains 21 unique people, including Wasim Akram once.
Sobers, Gavaskar and the historical Imran Khan are absent from the catalog and
are included as separate, identity-checked historical controls. They never enter
population denominators. ICC crosschecks expose incomplete/disagreeing historical
balls figures; these controls are marked incomplete rather than assigned an
invented full-career strike rate or treated as comparable complete-career scores.

## Phase 3 — select the smallest validated structural change

`adaptive_012_broad_quality_gate` becomes **career-impact-v4**:

- Symmetric bounded Model C, lambda 0.12, quality gate 30-70, contribution gate
  20-60 and symmetric evidence gating. The stronger discipline is protected.
- Smooth per-discipline ceilings using effective-innings progression 15-60;
  the old fewer-than-30 provisional badge remains metadata only.
- Retain 80:20, prior 12, current output scales and format references. The audit
  does not establish a statistically optimal replacement for those choices.
- Retain strict missing-input eligibility. Reweighting available metrics is
  rejected for this release: hiding BF increased scores in about 2,000 observed
  format records, with a maximum increase of 14.94 in the masking experiment.

The broader quality gate recognizes useful sub-specialist secondary performance
when accompanied by substantial career output and exposure; it does not require
both skills to match a specialist reference. This is an explicit construct and
calibration decision, not a discovered natural constant. Anonymous two-skill
examples and the entire benchmark group assess the effect; no player's name or
role is an input to the score.

In verified international careers, v3/candidate respectively have 4,369 rated
people, mean 45.44/45.36, median 43.97/43.87, 62/65 at 80+, 2/2 at 90+, and 0/1
at 95+. There are no rounded 100s or lost ratings. These are observations, not
acceptance quotas. Opposition effects remain unadjusted, so the report includes
separate Full Member/associate diagnostics rather than claiming context parity.

## Phase 4 — validate and version

Release gates cover exact frozen-v3 replay; selected-shadow/serving parity;
finite 0-100 output; primary protection; component symmetry and monotonicity;
primary-switch and 29/30 evidence continuity; zero versus missing values;
filter/name/role invariance; unchanged recent/season ratings; public consumer
agreement; and rollback/cache isolation. The candidate engine uses full precision
before public rounding. Provisional estimates can exceed 80 and remain visibly
marked; the label no longer changes the numeric score.

Backend `CREASE_CAREER_IMPACT_MODEL` and frontend build
`VITE_CAREER_IMPACT_MODEL` default to `v4`. Set **both** to `v3` and deploy together
for rollback; remove both or set both to `v4` to restore. Frozen v3 is preserved
in `score_career_v3_population`. Model version enters backend population cache
keys, CDN query keys and browser snapshot guards. A model switch writes no career
totals or materialized rating rows.

## Phase 5 — delivery and continuing calibration

Production verification is complete on [Crease](https://crease-iota.vercel.app).
Profiles, the impact endpoint, directory and platform rankings agree on v4;
dashboard period ratings remain v2. Browser checks at 393x852 and 1440x900 pass
score/explanation, model-cache-tag and format-switch checks without horizontal
overflow or JavaScript errors. The release passed 283 relevant backend tests,
20 frontend tests and the production build. Evidence and deployment identifiers
are in the [validation record](reports/impact-v4-validation-2026-12-24.json).

Deploy the versioned explanations and score together; verify profile, directory,
platform-category ratings and dashboard scope in production, including mobile.
Keeping/fielding, pressure, opposition and era adjustments remain explicitly
missing. Source completeness and validated role/debut metadata are prerequisites
for stronger historical fairness claims. Future calibration must repeat these
reports rather than force the mean or a quota of elite scores.

Reproduce the audit using the committed compressed snapshot:

```powershell
python -m pip install -r requirements-analysis.txt
python scripts/audit_career_impact.py --snapshot docs/reports/impact-input-2026-12-24.json.gz --full-grid --charts
```

The command writes an uncompressed local JSON, a compressed report and a full
all-player/all-scenario CSV under `data/analytics`. It performs no database
writes. A fresh snapshot is opt-in (`--refresh-snapshot`) and uses a PostgreSQL
repeatable-read, read-only transaction.
