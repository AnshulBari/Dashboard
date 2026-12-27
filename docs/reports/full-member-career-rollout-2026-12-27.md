# Full Member career quality rollout - 27 December 2026

The inventory found 152 candidate catalog entries: 119 already resolved to sourced career owners, 13 were already under identity review, and 20 unheld entries required further investigation. Those 20 are now accounted for by 7 verified career fills, 3 proven composite identities and 10 players whose apparent international appearances belong to reviewed non-international African Games fixtures.

## Verified career fills

Published full-format summaries supersede partial catalog records; their totals are never added to partial or duplicate full-career snapshots. The existing Career Impact v4 formula is unchanged; ratings were recalculated from the updated serving records.

| Player | Published international runs | Published international wickets | Career Impact |
| --- | ---: | ---: | ---: |
| Vikum Sanjaya | 20 | 9 | 43.46 |
| Chaturanga de Silva | 116 | 5 | 31.58 |
| Hasan Nawaz | 914 | 0 | 53.39 |
| Albert van der Merwe | 15 | 11 | 48.97 |
| Ryan Austin | 39 | 3 | 31.82 |
| Sufyan Moqim | 41 | 38 | 65.91 |
| Amjad Khan | 49 | 8 | 50.88 |

The 7 profiles now have 11 verified format records and 7 identity-bound refresh queues. Independent sources and original match registry evidence are recorded in [the identity review](full-member-identity-review-2026-12-27.md) and [reference decisions](../../data/reference/full-member-career-resolutions-2026-12-27.json). Sufyan Moqim remains searchable as Sufiyan Muqeem. His provider DOB conflict is retained in evidence; the reviewed PCB birth date has precedence over syndicated profile dates. Amjad Khan's England and Denmark appearances were independently confirmed as one person using the same original registry identity.

## Classification and identity safeguards

Six African Games fixtures are excluded from official statistics, based on the specific reviewed ICC-status reports. The original format and original scorecards remain intact and accessible, with a non-international notice. This does not relabel them as IPL. Legacy player-format aggregates affected by these fixtures are withheld until a verified source or recomputation is available; independently published official career records remain usable. Affected team and venue aggregates are rebuilt read-only from eligible completed matches/innings. Unknown phase/strength metrics remain unknown; mixed-format aggregations propagate unknowns. Tainted historical matchup pairs are withheld where their aggregate cannot be partitioned safely.

Three newly proven composite entries (Abdul Samad, R Sharma and Rahat Ali) are marked for identity review. Their combined totals and Career Impact are withheld rather than attributed to a guessed person. Original scorecard values and legacy aggregates are retained for a future validated split. These are separate from the match-classification reviews.

The write was transactional and backed up under ignored data/processed. Assertions confirmed unchanged counts/figures for original player rows, matches, batting/bowling scorecards and legacy batting/bowling aggregates. Only additive career/profile/queue/review records and verified display metadata changed.

## Repeatable quality audit

Run python scripts/audit_career_quality.py --output data/processed/career-quality.json to generate the read-only accounting, identity, completeness, freshness and Career Impact distribution report. It performs no provider requests, data writes or methodology calibration and does not run on public page requests. Existing scheduled import validators continue to reject invalid new source summaries before writing.

| Check | Before | After |
| --- | ---: | ---: |
| Missing Full Member source formats supported by official scorecards | 30 | 0 |
| Unverified Full Member career identities with official scorecard evidence | 20 | 0 |
| Stored published career format records | 8,494 | 8,505 |
| Reviewed match classifications | 0 | 6 |
| Accounting errors in selected serving records | 2 | 1 |
| Stale verified source owners | 0 | 0 |

The remaining accounting error concerns associate-nation catalog player Yasser Nazir, whose legacy T20I batting innings exceed matches. It remains flagged for independent source verification; no guessed correction was applied. The report also retains 24 identity holds and 4 unresolved source-alias owners. Coverage completeness is not a claim that every historical metric was published; unknown inputs remain unknown and can make a career unrated.

Full baseline and post-update distributions, including role/format eligibility and percentile bands, are in [before](career-quality-before-2026-12-27.json) and [after](career-quality-after-2026-12-27.json). These observations are not targets for forcing ratings.

Local verification: 24 real-browser scenarios passed across 393x852 and 1440x900 with no JavaScript errors or horizontal page overflow, covering all 7 filled profiles, withheld mixed identities, classification notices, original scorecards and corrected team/venue pages. All 575 active backend tests, 41 frontend tests and the production build passed. Deployment verification is recorded after release.

The completeness audit concerns full career-format summaries. Recent leaderboards still depend on indexed match coverage, and the existing importer restricts international fixtures to two Full Members. Broadening that acquisition to include Full Member appearances against associate teams is separate follow-up work; a complete career summary cannot supply dates or reconstruct missing recent innings.

## Production verification

Runtime commit `9477984` was pushed to `main` and deployed as `dpl_4rgYoexmtW3EDHXLBXBcPPH8LyHG`: [production](https://crease-iota.vercel.app), [deployment](https://crease-2hgr1lct7-ashray.vercel.app). Vercel confirmed `/` and `/api/health` with HTTP 200; functions remain in Tokyo (`hnd1`).

Production repeated all 24 browser scenarios at mobile and desktop sizes with no JavaScript errors or page overflow. Public API checks confirmed all seven updated profiles match their reviewed runs, wickets and recalculated Impact, all three new composite profiles withhold their combined totals, and all six original scorecards remain accessible with non-international notices. Team and venue APIs use the corrected catalog aggregates. The PCB DOB override is present in the production profile. Searches using Sufiyan Muqeem, Hassan Nawaz and JRMVB Sanjaya return their verified current names on the same existing UUIDs.
