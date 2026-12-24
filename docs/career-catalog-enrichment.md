# Career catalog enrichment — 24 December 2026

This milestone improves coverage and identity evidence without changing
`career-impact-v4`, its fixed references, 80:20 weights or format aggregation.
It follows the frozen calibration snapshot; that snapshot remains reproducible.

## Reviewed corrections

The identity reference contains 52 decisions: five wrong-person replacements,
24 verified identities, two independently published ICC format-gap resolutions,
and 21 entries combining different people. The latter remain withheld from
career/recent/season leaderboards and automatic source refresh until their
underlying match records can be separated safely. Original scorecards, legacy
aggregates and ingestion baselines are retained. This is not a namesake split.

Jamie Overton was linked to twin Craig; the Cricsheet register itself has a bad
full-name alias for Jamie. Name aliases, portraits and shared birthdays alone
cannot justify an identity binding. The review also corrects Wasim Jr, Imran
Khan jnr and Vaibhav Sooryavanshi. A supplemental check also replaces Khan
Arbaaz's incorrectly linked Lerotholi Gabriel summary with his own ICC record:
the two published full names and birthdays differ, and Khan's two-match,
17-run summary agrees with his actual catalog cards. Every replacement checks the expected previous
provider identifiers, published full identity and actual match/team context.

The historical Garfield Sobers, Sunil Gavaskar and Imran Khan receive distinct
ICC-bound profiles. They cannot be merged into modern players with the same
name. Their official ICC career summaries preserve unavailable balls-faced
metrics as unknown. Profiles disclose when a rating cannot cover all recorded
disciplines; no invented strike rate or formula exception is introduced.
If a verified published primary discipline cannot be rated, the public overall
rating is unavailable. The unchanged v4 component score is retained separately
as `available_discipline_score`, with `eligibility_status=missing_primary_inputs`.
A specialist bowler's unavailable tail-end batting does not suppress a valid
bowling-led rating. This prevents Gavaskar's occasional bowling score from
being presented as his career greatness, without inventing batting inputs.
This presentation policy has its own `published-primary-v1` cache/observation
version, independent of the unchanged v4 scoring model. Cached old ratings
cannot hydrate into the revised profile after the deployment.

The original 293 unresolved catalog entries are not all solved: 25 have reviewed
bindings, two are mixed identities, and 266 still need investigation. Additional
mixed identities were found among previously sourced entries. Identity coverage
and numerical completeness are separate assessments.

The empty Wesley Madhevere alias now resolves to the established W Madhevere
career owner through its verified ICC link. It no longer publishes a second full
career or duplicates the refresh queue. No original scorecards were rekeyed.
Other data-bearing legacy aliases are inventoried in the
[source alias review](reports/career-source-alias-review-2026-12-24.json); they
need explicit reconciliation of overlapping/disjoint match identities before
any merge. A shared provider ID alone is not proof that two catalog names are
the same person. Source-owner counts are not a deduplicated player population.

## Published metadata and career dates

`player_profile_records` stores normalized roles, allrounder subtypes, batting
and bowling styles, DOB and per-field public provenance. Verified broad roles
are also materialized into `players` for existing filters. ICC detail metadata
takes priority over Cricbuzz for equivalent facts; detailed allrounder subtypes
can come from Cricbuzz. Catalog rows fill gaps without erasing richer verified
metadata. A numeric ICC ID alone no longer fabricates technique provenance.

`player_career_records.first_match_date` records an exact, published per-format
debut, paired with the source's last appearance. ICC detail slash dates are day
first, ICC catalog birthdays are month first, and Cricbuzz has explicit English
month/ISO dates. ICC catalog `debut` can mean first-class debut and is deliberately
ignored. Missing dates never become catalog-first-match dates or invented eras.
Profiles display verified per-format year spans, rather than suggesting that a
partially known aggregate debut covers an entire international career.

Existing cached source summaries predate the new debut parser. The existing
quarter-hour worker gradually fills those dates. A one-time metadata queue
request brings eligible sources forward without changing failure backoffs,
normal batch limits or provider request limits. It cannot guarantee a date
where the publisher has none. Each request is marked to avoid permanent loops.

## Monitoring and operations

`GET /api/catalog/status` includes cached aggregate `career_refresh` health:
queue/due work, retries, successful-check freshness, verified source coverage
and held identity count. Due work is ordinary queued work, not an outage. Active
appearance within 365 days uses daily refresh; older/unknown appearance uses
30 days, with three days of grace. Last appearance does not assert retirement.
No provider calls, player identifiers, raw errors or credentials enter this
public health response. A cache miss uses three bounded aggregate queries.

`python scripts/audit_career_health.py` is a read-only audit. Optional comparison
of independently verified input hashes can detect same-facts/same-model rating
drift. Automatic collection or outbound alerts are not enabled by this release.

`python scripts/enrich_career_catalog.py` previews the verified import; `--apply`
creates a local ignored backup and uses one database transaction. The additive
migration is `database/migrations/20261224_career_profile_metadata.sql`.
`python scripts/queue_career_metadata.py` previews the one-time queue request;
apply only after the metadata-capable worker is deployed. `--apply` keeps the
quarter-hour schedule and 40-player production batch unchanged.

See the [import report](reports/career-enrichment-2026-12-24.json) for actual
counts and decisions. To reverse a data correction, restore its backed-up
source/profile/identity/queue rows transactionally; do not recompute legacy
baselines from full-career totals. Formula rollback remains the separate v3/v4
deployment setting documented in [impact rollout](impact-rollout.md).
