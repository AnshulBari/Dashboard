# Career data quality audit

Run the offline audit from the repository root:

```powershell
python scripts/audit_career_quality.py --output data/analytics/career-quality.json --as-of 2026-12-27
```

The CLI loads `.env` before opening `DATABASE_URL`. It uses a read-only,
repeatable-read PostgreSQL transaction (or SQLite `query_only`) and performs no
provider calls, schema initialization, data updates, or commits. Omit `--as-of`
to use the current UTC instant. A date selects midnight UTC. An explicit clock
and unchanged database produce the same report. `--detail-limit 0` returns
complete counts without individual findings; the default includes 200 details.

`career_quality_snapshot(db, now=..., detail_limit=...)` is the reusable service.
Its fixed set of compact-table and aggregate scorecard reads does not grow with
the number of players. It never reads deliveries. It belongs in operator
scripts, not player requests or leaderboard paths.

The JSON includes:

- Necessary batting/bowling accounting violations, such as not-outs exceeding
  innings, more than two innings per Test match, or milestone/boundary runs
  exceeding known total runs. Unknown values are never interpreted as zero.
- Missing Full Member full-career formats supported by actual completed
  regulation batting or bowling scorecards, across all locally stored years.
  Affiliation alone and empty metadata aliases do not establish participation.
- Held identities, unverified careers with scorecard evidence, and shared
  provider identities across independently served owners. Reviewed aliases
  sharing one full-career snapshot are counted once by the serving selection.
  Empty aliases resolved through the existing ICC fallback are informational.
  Professional and legal name differences alone produce no conflict finding.
- Stored `match_classification_reviews` are read automatically, without
  exporting their reasons or evidence. Explicit reviews can also be passed as
  `match_classification_reviews=[{"match_id": "...", "status": "disputed"}]`.
  Accepted statuses are `uncertain`, `disputed` and `non_international`.
  These matches receive a classification finding and are excluded from
  historical missing-format evidence; they do not justify a career backfill.
  A date or opponent alone never establishes a classification exclusion.
- Existing `career_health` freshness counts and policy: a recent appearance
  within 365 days uses a daily refresh plus three days of grace; older or
  unknown appearance dates use 30 days plus three days. Last successful checks
  determine staleness. A pending due check or a new failed attempt does not
  establish freshness or prove a scheduling failure.
- Current serving Career Impact distributions for International, Test, ODI,
  T20I and T20, including Full Member subsets. Established `rated`,
  `provisional` and `unrated` counts are disjoint; `scored` includes the first
  two. Percentiles and bands describe observations, with no target shape,
  ranking requirements or model recalibration. The existing scorer and scope
  combination are reused, including published primary-discipline eligibility.

Source URLs, published provider identifiers, names, raw review evidence and
retry error text are omitted. Finding details contain local player IDs so an
operator can investigate them. Do not treat this operator report as a public
status endpoint. The CLI emits a generic failure result instead of exception
text, and exits 2 for unavailable or unconfigured audits. Findings keep exit 0
so the JSON can be reviewed without treating incomplete data as a process
failure. `status=attention` means there are findings or freshness attention;
`incomplete` means checks were skipped because optional schema is unavailable.

Review accounting errors first, then identity holds/aliases and missing source
formats. Refresh stale verified sources through the existing refresh workflow.
Rerun the report against the same date to measure changes. Restricted
post-2000 catalog totals are partial baselines: the audit never expects them to
equal full careers, never reconstructs missing matches, and never infers a
career format from affiliation or another format's totals. Zero-dismissal
averages and zero-wicket averages may legitimately be unknown.
