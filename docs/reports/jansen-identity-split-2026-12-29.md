# D Jansen identity separation

The shared catalog entry combined two independently verified people:

| Player | Registry | ICC | Cricbuzz | Date of birth | National team |
| --- | --- | --- | --- | --- | --- |
| Duan Jansen | 8dc152d1 | 70815 | 18523 | 2000-05-01 | South Africa |
| Dollin Jansen | c90346a0 | 88080 | 28502 | 2006-03-10 | Isle of Man |

Original roster and registry evidence covers all 24 affected fixtures, including
two Dollin appearances with neither batting nor bowling. The source paths and
digests are retained in [the reviewed plan](../../data/reference/identity-split-jansen-2026-12-29.json).
Fresh ICC/Cricbuzz profiles were fetched on 29 December; the
[official IPL profile](https://www.iplt20.com/players/10dd4c2a-b621-439e-b2e9-468f52ed4ec5/duan-jansen/stats)
also corroborates Duan's identity and single IPL appearance.

## Applied ownership and statistics

The old UUID `835857da-840a-4e6f-903d-95683d0be611` remains held and retired. Its
bookmark offers both people. The new registry-owned profiles are:

| Player | Profile UUID | International runs | International wickets | Career Impact |
| --- | --- | ---: | ---: | ---: |
| Duan Jansen | 43791e4c-1845-54ad-aeb9-1613da99be87 | 81 | 21 | 52.48 |
| Dollin Jansen | 79c3ec94-b662-55a3-8c62-a54a7c2230c0 | 370 | 4 | 42.77 |

Duan's full records cover five ODIs, four T20Is and one IPL appearance. His
international defaults show South Africa; the IPL view shows Mumbai Indians.
Dollin's full record covers 21 T20Is. The retained match catalog contains only
17 of those appearances; its partial totals are not presented as his full career.
Both Career Impact v4 and Recent Impact v3 keep their existing mathematics and
recalculate from the separated inputs. Duan's recent international record now
contains nine matches, 81 runs, 21 wickets and Recent Impact 32.74.

ICC reports Dollin's T20I balls faced as 324 and his role as All-rounder, while
Cricbuzz reports 325 and Bowler. The complete ICC career record and official role
were selected without blending providers. Both providers agree on runs, wickets
and the identity facts above. The discrepancy remains explicit in the plan.

## Preservation and coverage

Read-only verification matched the original 24 fixtures, 46 innings, 367 batting
rows and 271 bowling rows. The only ownership changes were the reviewed player,
bowler, fielder and award IDs; all other scorecard figures and row IDs remain
unchanged. Old mixed career baselines, legacy career totals and historical
matchup aggregates remain protected on the retired anchor. Source-proven lineup
metadata, new unmanaged baselines, independent careers and refresh queues were
added to the separated owners. Derived recent/season snapshots were refreshed.

Fixtures 1549524, 1549531 and 1549532 passed validation and were imported in the
same backed-up transaction. The original 27 December source-index cohort is now
388/388 complete, with no missing cards or import reviews. On 29 December, one
older Test has aged out of the rolling window, so the live denominator is
387/387. Forty indexed fixtures still have other held player identities; those
warnings remain. Neither figure is an independent census of every official match.

## Validation

A full PostgreSQL rehearsal succeeded and rolled back before the actual write.
The apply used an affected-row preimage guard and compressed backup, and its
replay validates as `already_applied`. The original identity-review protection
remains in place for the ambiguity anchor.

Backend and frontend checks cover unmanaged/managed contributions without double
counting, DNB appearances, original-source mismatches, changed preimages,
unknown/live references, conflicting target histories, shared aliases, profile
choices, retired-player search and format-preserving links. Desktop/mobile
browser checks cover both people, the old bookmark, supported format switches
and unsupported-format fallback.

## Production release

Runtime commit `168d9d3` was pushed to `main` and deployed successfully on
29 December 2026. Vercel deployment `dpl_Cx3ETzZ8KDTf5UwwVtMVJzC7XB2n`
is available at [Crease](https://crease-iota.vercel.app), with the backend
remaining in Tokyo (`hnd1`). The production home and health endpoints both
returned HTTP 200.

The final active backend regression suite passed all 681 tests. The frontend
catalog/cache, career coverage, portraits, names, player-card metrics, recent
coverage and identity-choice checks passed all 50 tests. The Vercel production
build succeeded.

Production browser checks passed at 393 × 852 and 1440 × 900. They exercised the
old bookmark's two-person chooser, both independent careers, supported format
switches, correct country labels and distinct autocomplete results. From an
ODI-filtered search, Duan's link retains ODI while Dollin's link opens his default
international record. Both viewports had no horizontal overflow or page errors.

The post-commit, read-only data verification also confirmed unchanged figures in
all original 24 fixtures, the two independent source-backed career records,
registry ownership, refreshed recent totals and the coverage counts above.
Compressed preimage backups and the detailed verification artifacts are retained
locally under the ignored `data/processed/` directory.
