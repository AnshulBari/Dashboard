# Recent international coverage rollout

The acquisition scope now includes men's official internationals involving at
least one ICC Full Member. A Full Member's performances against associate teams
contribute to its players' recent statistics. Associate-only matches, women's
matches and other domestic leagues remain outside the importer scope. Existing
IPL ingestion and season-specific leaderboard behavior remain in place.

## Source audit and data update

The reviewed audit used an explicit 2025-06-27 through 2026-12-27 window and fresh
2025/2026 men's Cricsheet archives acquired on 27 December. The website continues
to advance its own rolling window by calendar date. Archive digests, acquisition
timestamps, fixture fingerprints, expected totals and identity decisions are
retained in [the source reference](../../data/reference/recent-window-backfill-2026-12-27.json).

| Source-indexed format | Expected | Complete before | Added | Complete after | Awaiting review |
| --- | ---: | ---: | ---: | ---: | ---: |
| Test | 58 | 58 | 0 | 58 | 0 |
| ODI | 106 | 98 | 6 | 104 | 2 |
| T20I | 224 | 219 | 4 | 223 | 1 |
| Total | 388 | 375 | 10 | 385 | 3 |

There are no remaining unreviewed missing fixtures or invalid compact cards in
this index. Fixtures 1549524, 1549531 and 1549532 remain unimported because their
D Jansen registry binding resolves to a reviewed composite identity. The
importer rejects held identities before writing player bindings or career
contributions. A future independently validated identity split is required.

The 385 complete fixtures include 46 with held batting/bowling identities. Their
original scorecards remain intact; those player identities remain withheld from
ratings. A further three source rosters contain a held player who did not bat or
bowl, so they are not counted as held player-summary cards. These limitations
remain visible even after the safe imports finish.

This is completeness against published source fixtures. Cricsheet publication
can lag results and withholds some fixtures, including Afghanistan matches. The
index is not an independent census of every official international, and the API
always returns `globally_verified: false`.

## Statistics and safety checks

The new fixtures feed the same date-bounded batting, bowling, qualification and
Recent Impact v3 queries as the rest of the recent leaderboard. Its arithmetic
and Career Impact v4 were not recalibrated. Legacy player/team totals and
affected venue/season snapshots are refreshed transactionally. Full published
career records remain under their separate provider refresh schedule.

A verified compressed backup preceded the first write. After the backfill,
read-only comparisons confirmed exact original values and counts for all 1,076
backed-up recent matches, 2,245 innings, 18,995 batting rows and 13,351 bowling
rows. The 375 source-matched international subset and all 10 additions reconcile
with source totals. Identity-review, identity-link and match-classification
hashes remain unchanged. Career/profile record counts remain stable; scheduled
source refreshes during the rollout updated their freshness/content timestamps,
so their whole-table hashes are not asserted unchanged.

Two legitimate concussion-replacement innings contain 12 batting participants:
1478863 (Zimbabwe) and 1528705 (Australia). Completeness follows reconciled
runs/extras, wickets, legal balls, team identity and participant records rather
than imposing an incorrect eleven-participant limit.

No deliveries are added to the serving database. Annual source archives and
operator backups stay outside the deployment.

## Operation and verification

The existing completed-scorecard schedule remains active every 15 minutes; its
latest checked runs succeeded. The career refresh schedule also remains active.
Annual catch-up now spans both years of the rolling 18-calendar-month window,
uses bounded batches and resumable year/fixture checkpoints, and refreshes
deferred new-card analytics on completion. Existing unmanaged catalog cards are
not enrolled into baseline deltas. Failed source members are quarantined without
rolling back valid members or their source metadata.

The public coverage snapshot is included with recent leaderboard responses and
is available at `/api/catalog/recent-coverage`. Its short application cache and
edge policy avoid repeated audits. Source acquisition freshness and content
revision are separate, so unchanged checks do not invalidate historical caches.

PostgreSQL initially repeated the batting/bowling coverage aggregates 436 times
for a T20I request. Materializing those two bounded aggregates makes each execute
once. Measured PostgreSQL execution fell from 2,795 ms to 101 ms; all returned
rows and coverage counts remain identical across the four international scopes.
This is a database-plan measurement, not a claim about every visitor's total
page-load time. SQLite retains its existing compatible SQL.

All 659 active backend tests, 45 frontend checks and the production frontend
build passed. Ten browser scenarios passed locally and on production at 393x852
and 1440x900, covering source warnings, format/sort changes, bowling metrics,
IPL season behavior and page overflow. Public production APIs independently
confirmed all four format scopes and the final 385/388 coverage counts.
Two additional production browser scenarios verified both innings of newly
imported fixture 1558235 at mobile/desktop sizes, including source totals,
batting/bowling row counts and scorecard width without horizontal scrolling.

## Production release

Runtime commit `7a9a808` was pushed to `main` and deployed as
`dpl_4rvoo7JKmKL3f5SFFHaLrVbiUim7`:
[production](https://crease-iota.vercel.app),
[deployment](https://crease-hyayejm7q-ashray.vercel.app).
Vercel verified `/` and `/api/health` with HTTP 200; functions remain in `hnd1`.

The optimized release repeated all 12 production browser scenarios without
JavaScript errors or horizontal page/scorecard overflow. Independent public API
checks confirmed the exact final counts for International, T20I, ODI and Test,
including replacement innings and held-identity warnings. The normal scheduled
scorecard check also succeeded at 09:30 UTC on 28 December. The final report
commit changes documentation/reference evidence only and requires no further
runtime deployment.
