# Separating composite player identities

A shared initial or surname is not an identity. A reviewed split retains the
original composite UUID as a held ambiguity anchor and creates stable player
UUIDs from the original registry identifiers. An independently verified existing
person keeps their original UUID instead of receiving a duplicate profile.
Old bookmarks offer the verified
profiles; they never redirect to a guessed person. Search suggestions show the
separated people with their published names and countries.

Apply `database/migrations/20261228_player_identity_splits.sql` before deploying
the profile chooser. This additive, RLS-enabled table stores reviewed ownership
provenance, separately from one-to-one `player_identity_links`.

## Review inputs

The plan lists independent names, birth dates, countries, provider IDs, source
profile hashes and every original registry-owned roster appearance. Include
players who did not bat or bowl. Each match is tied to an original source member
and SHA-256 digest; date, format, teams, participant figures, dismissal owners
and award owners must reconcile. Unknown affected foreign keys, live references,
existing target histories and ambiguous alias relationships fail closed.

A populated existing owner requires an explicit `existing_owner` review: exact
player and full-reference hashes, matching published ICC identity and birth date,
and original registry proof for every match-bound reference. All source bindings
must identify that person. Holds, global identity links, existing ingestion
baselines and unknown references still block reuse. Their original compact rows
stay in place and contribute once when the separated baseline is rebuilt.

Previously saved provider records on the composite remain blocked by default.
An explicit `quarantined_source_records` review may retain exact, hash-bound
career and refresh-queue rows on the held anchor. Its provider ID must match the
independently verified owner. No record is copied to a child; each child receives
a freshly validated complete career source and refresh binding. Unlisted,
changed or profile-metadata records still fail closed.

The first reviewed example is
[`identity-split-jansen-2026-12-29.json`](../data/reference/identity-split-jansen-2026-12-29.json).
Its raw source archives and provider payloads remain local operator inputs and
are excluded from deployment. The source paths/digests bind a review to retained
evidence; normal provider refreshes do not mutate that historical plan.

The [Usman Khan review](../data/reference/identity-split-usman-khan-2026-12-29.json)
demonstrates reusing an existing Pakistan profile while separating the France
namesake and retaining the old mixed entry's provider records under its hold.

## Operator workflow

Preview without writes:

```powershell
python scripts/split_player_identity.py --plan data/reference/identity-split-jansen-2026-12-29.json --report data/processed/split-preview.json
```

Pass the returned `preview.state_hash` to `--rehearse --expected-state-hash HASH`
to exercise the backed-up transaction and roll it back. After validation, use
`--apply --expected-state-hash HASH`. The operation takes the existing scorecard
writer lock, checks the exact affected preimage, writes a compressed backup,
applies all changes and commits only after the full validation succeeds.
Replaying the same retained plan reports `already_applied`.

Only source-proven match-bound player, bowler, fielder, award and lineup IDs move.
Scorecard row IDs and figures remain intact; a corrected award can advance the
fixture's audit timestamp. Proven missing lineup metadata is added without
registering unmanaged historical matches as new imports. New ingestion baselines
contain only that person's unmanaged compact contributions; tracked matches are
added once. Mixed legacy baselines and unsplittable historical aggregates stay
quarantined on the retired anchor. Recent and affected season snapshots rebuild
from compact cards. Independently verified full-career records and source-bound
refresh queues attach to each new owner.

The operator also supports specifically reviewed blocked scorecards in the same
transaction. It releases only the matching identity-related review, validates
the full import, and clears the source-index review only for the same fingerprint.
Any new validation failure rolls the transaction back. Public requests never run
the operator, read archives or fetch external providers.
