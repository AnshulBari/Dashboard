# Full-career summaries and catalog coverage

Player career totals and match-catalog coverage are separate datasets. A verified
career summary covers a player's full published career in its stated format,
including years before 2000 and opponents outside the twelve Full Members. It
does not imply that Crease has a scorecard for every match in that career.

International combines Test, ODI and T20I records. The existing `T20` selector is
IPL only; it must not import all domestic Twenty20 cricket into an IPL total.
Tournament, season, opponent, venue, year and match-by-match views continue to
describe the scorecards actually present in the catalog. Recent Impact uses its
own 18-month scorecard window, rather than full-career totals.

## Source selection and safety

Published summary counts are bound to a catalog player through a stable provider
ID and corroborating names, country and/or birth-date evidence. Ambiguous
identities and structurally inconsistent records are held for review. Similar
names alone are insufficient to replace a career. The import records source
URLs, check times, missing fields and a fingerprint of the normalized facts.

`player_career_records` stores the verified summaries by player and format. The
shared career query layer selects one complete sourced record in place of that
format's legacy aggregate. It never adds a full-career source total to the old
partial total. Original aggregates and scorecard ingestion baselines remain
available; later scorecard imports cannot overwrite the sourced career record.

Unavailable balls, boundaries, dot-ball or innings-phase data stay unknown.
Crease does not copy partial-catalog advanced metrics beside full-career
denominators or treat unavailable values as zero. The profile shows an em dash
for unavailable summary fields and hides unreported phase/dot-ball sections.
An international total is unknown when a contributing format lacks the required
field. Verification of a full-career summary does not mean every metric is
available for it.

Career Impact v3 is recalculated from the selected format-level career counts
using the [documented methodology](impact-score.md). Missing exposure data can
make a discipline ineligible for a score; unverified formats remain explicitly
identified as partial catalog coverage. The profile, directory, impact endpoint
and career analytics use the same selected source records.

## Refresh and delivery

`career_sync_players` retains reviewed identities and a bounded refresh queue.
Active careers are normally due daily; older careers are due monthly. A newer
completed catalog match can bring a player forward for another check. The
protected `/api/internal/career-summaries` job processes small, rate-limited
batches and backs off after failures, retaining the previous verified record.
The accompanying Supabase schedule runs at minutes 7, 22, 37 and 52 each hour
once installed, with a limit of 40 players per batch. It reuses the existing scheduled-job secret in Vault; the public
browser never contacts source providers or receives that credential.

A changed facts fingerprint advances the catalog revision used in API cache
URLs and backend career-population cache keys. Rechecking unchanged facts updates
the source check time without creating a new statistical revision. Source
attributions are grouped per source page and display the oldest known check date
among their listed formats, so a fresh check in one format does not imply every
format was refreshed at the same time.

The database migration and scheduler SQL are setup artifacts, not proof that a
particular deployment has completed its backfill or enabled its schedule. Import
and deployment reports should state verified and unresolved counts explicitly.

## Backfill operations

`scripts/fetch_player_careers.py` accepts an identity plan, a resumable cache
directory, and a separate errors report. It uses two workers and at most two
requests per second. `--provider ICC` selects international summaries;
`--ids` limits a follow-up batch. Denials/rate limits stop queued requests.
A cache file is evidence to validate, rather than automatic permission to import.

`scripts/backfill_player_careers.py --plan PLAN --cache-dir CB_CACHE
--icc-cache-dir ICC_CACHE --report REPORT` previews identity and format coverage.
Adding `--apply` writes the verified records and their reviewed refresh identities
in one transaction, after saving the previous overlay/queue as a rollback file.
`--migrate --apply` installs the additive PostgreSQL migration first. Ambiguous
source identities are held; existing match aggregates and baseline tables are
never updated by this import.

The source queue retains provider IDs and identity evidence for future scheduled
checks, so profile requests do not repeat discovery or download provider pages.
ICC can fill a missing Cricbuzz international format only after names and birth
dates identify the same player. Per-format source attribution is preserved.

Career v3 uses fixed format references. A profile therefore queries and scores
only its own career records; recent leaderboards still build their complete
comparison cohorts. PostgreSQL schema detection uses one metadata query per
serving engine, rather than several cold-start inspection round trips.
