# Player names and canonical profiles

Crease displays source-published professional names, such as Gautam Gambhir and Sachin Tendulkar. Legal names, original initials and reviewed historic names remain searchable. A professional name is not manufactured by expanding initials or deleting middle names.

`players.canonical_name` and every original scorecard foreign key remain unchanged. `players.full_name` materializes the verified professional name from `player_profile_records.fields.display_name`. The separate `legal_name` field and field-level provenance retain the published legal name. Search aliases use a per-player `pname:<uuid>` namespace, allowing genuine namesakes to retain the same text without sharing a profile.

The additive `player_identity_links` table links only exact reviewed UUID pairs. Runtime readers reject self-links, chains, cycles, missing destinations and identities under review. A data-bearing player is never merged merely because initials, surnames, portraits or provider IDs match. The older conservative fallback for entirely empty profiles remains available.

Profiles return `id` and `canonical_id` for the canonical data owner, plus `requested_id`. The frontend replaces an alias URL while preserving the selected format and fragment, reusing the fetched profile to avoid a second load. Suggestions group verified aliases under that UUID.

Recent and tournament statistics combine reviewed original innings and deduplicate `(canonical player, match, innings)` before aggregation. Full-career summaries are selected once per canonical player and format, preferring the canonical owner's source; overlapping summaries are never added. Original legacy summaries and scorecards are retained. Legacy batter/bowler matchup summaries lack per-match provenance and remain partial rather than being combined with unknowable overlap.

Published names require an explicitly verified identity binding before becoming materialized display names. Later scheduled refreshes can update an already verified name from the same provider/player identity; a different or unverified source cannot replace it. Alias appearances enqueue the canonical refresh identity. Duplicate queues are removed only for reviewed links, and health monitoring recognizes their shared canonical queue.

To replay the reviewed update:

1. Apply `database/migrations/20261226_player_identity_links.sql`.
2. Run `python scripts/backfill_player_names.py` to preview retained verified source bindings and the reviewed reference decisions.
3. Run `python scripts/backfill_player_names.py --apply` after validation. It writes a local ignored backup before a single transaction. It does not fetch providers, alter impact formulas, rekey scorecards, sum full-career records or commit Git changes.

Reference decisions and evidence: [player-name-resolutions.json](../data/reference/player-name-resolutions.json), [identity review](reports/player-name-review-2026-12-26.md).

Historical CDN requests and browser snapshots carry the independent `published-names-v1` presentation version. Name and link updates also advance the catalog revision, preventing prior initials and duplicate profile URLs from remaining in cached pages.
