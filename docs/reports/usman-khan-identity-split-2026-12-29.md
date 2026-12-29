# Usman Khan identity separation

Original match registries identify two people in the shared catalog profile:

| Person | Registry | ICC | DOB | Country |
| --- | --- | --- | --- | --- |
| Usman Khan | bafb9238 | 67777 | 1995-05-10 | Pakistan |
| Usman Khan / Usman Riaz Khan | e8a552ef | 86975 | 1990-10-06 | France |

Usman Shinwari (`f0e722e0`) is a separate control identity. No fixture referencing
the mixed entry was assigned to him. The retained proof is in the
[reviewed plan](../../data/reference/identity-split-usman-khan-2026-12-29.json).

The original 79 fixtures referencing the mixed UUID all reconcile to their
registry-owned participants: 38 Pakistan and 41 France. Three additional rosters
prove appearances with neither batting nor bowling. A fourth fixture, ODI
`1443556`, already contains the Pakistan player's correct 12 runs from 17 balls
under his existing UUID. All 83 appearances are included in the review.

## Preserve the genuine Pakistan profile

The Pakistan profile `4ede8ada-aca1-4e94-9133-6539d12baaa5`, historically named
`Usman Khan (2)`, is independently identified by ICC 67777, DOB 1995-05-10,
published career records and original fixture 1443556's registry `bafb9238`.
It keeps its UUID and original ODI row. The migration does not create a second
Pakistan profile or move that already-correct row. Exact player and full-reference
hashes protect this reuse; unexpected records or ownership changes block it.

France receives registry-owned UUID `12648dd1-1329-59bb-aaad-07d33faf8cba`.
The mixed UUID `b3e1e362-9855-4b70-95c9-30e75dc1deac` remains held and supplies
a two-country chooser. Its old ICC 86975 career record and refresh queue remain
unchanged and quarantined under the hold, with exact row hashes in the plan.
Each real person receives independently fetched career/profile data and an
identity-bound refresh queue. Source records are replaced whole, never added.

## Source selection and disagreements

Fresh complete ICC records supply both careers. Pakistan's record contains two
ODIs with 51 runs and 40 T20Is with 491 runs. [Cricket Australia's player
profile](https://www.cricket.com.au/players/CA%3A7764/usman-khan) independently
corroborates the identity and these totals. Cricbuzz reports 39 T20Is with the
same batting totals; the retained played source rosters also cover 39. The reason
for ICC's additional match is unestablished. No extra played card is invented.

France's ICC record contains 42 T20Is, 503 runs and 55 wickets. The
[official France squad document](https://www.francecricket.com/wp-content/uploads/EDF-MAS-2021.pdf)
corroborates the national-team context. Two separate Cricbuzz profiles contain
divided histories whose runs sum to 509 rather than ICC's 503; they are not
combined. ICC's bowling denominators are 697 balls and 821 runs conceded,
while the retained compact cards contain 691 and 816. Official full-career
statistics use the complete ICC record; original compact figures stay intact.
ICC labels the France player Bowler; Cricbuzz's role differs. The official role
is retained. These differences remain explicit in the reviewed plan.

Career Impact v4 and Recent Impact v3 retain their existing formulas and
recalculate from the corrected ownership and selected source data.

## Validation and release

The full transaction passed rehearsal and rolled back before production apply.
The actual apply committed with a compressed preimage backup and an unchanged
affected-row hash. Read-only verification confirmed all 83 matches, 169 innings,
1,444 batting rows and 984 bowling rows retain their original IDs and figures;
only the reviewed player, dismissal and award ownership fields changed. The
Pakistan player's already-correct ODI row stayed in place. Old opaque aggregate
rows and the two explicitly quarantined provider rows remain unchanged on the
held anchor. The recorded plan replays as `already_applied`.

| Profile | International runs | International wickets | Career Impact v4 |
| --- | ---: | ---: | ---: |
| Pakistan | 542 | 0 | 29.23 |
| France | 503 | 55 | 78.43 |

Both profiles have independent ICC refresh bindings. The source-indexed recent
fixtures with held identities decreased from 40 to 25. The frozen 27 December
cohort remains 388/388 complete; the current 29 December window remains 387/387
because one older Test has aged out. These are source-index counts, not an
independent census of all official cricket. Other identity warnings remain.

The read-back also exposed a general recent-view match-count issue: the Pakistan
player had 20 verified appearances but only 17 batting innings, and the existing
query counted 17 matches. Recent activity now includes verified playing lineups
from fixtures with actual play, without adding batting/bowling innings, runs,
balls or dismissals. Duplicate reviewed aliases count once; live, future,
expired and no-play lineup entries do not add appearances. Missing lineup schema
retains the legacy card-only fallback. Schema discovery remains cached and uses
the existing metadata query, rather than adding per-player requests.

His corrected recent record is 20 matches, 17 batting innings, 252 runs and 208
balls. Recent Impact remains 37.60: the performance evidence did not change.
`recent_appearances=source-lineups-v1` invalidates affected CDN and persisted
browser responses independently of the unchanged impact methodology versions.

All 709 backend regression tests and 54 frontend checks passed, and the
production frontend build succeeded. Browser checks on the first production
deployment passed for the country-labelled chooser, both independent careers,
the preserved Pakistan bookmark and unsupported ODI fallback at 393 × 852 and
1440 × 900, without overflow or page errors. The prior Jansen scenarios also
passed on both viewports.

Runtime commit `92111e2` was pushed to `main` and deployed as
`dpl_H2fZSSLWVEnBHZybCdvot28k943t`
([production](https://crease-iota.vercel.app)). The home and health endpoints
returned HTTP 200; the backend remains in Tokyo (`hnd1`). Final browser checks
passed at both 393 × 852 and 1440 × 900, including the emitted appearance cache
version and production recent-player response with 20 matches, 17 batting
innings, 252 runs and 208 balls. Neither viewport had horizontal overflow or page
errors. The prior Jansen split also passed its full browser regression scenarios
on the final deployment.

The compressed affected-row backups, retained provider/source evidence and
post-commit read-only verification are kept locally in the ignored
`data/processed/` directory. No new fixtures were imported in this phase.
