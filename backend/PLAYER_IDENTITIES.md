# Empty profile recovery

Some searchable display records have no statistics because the historical
catalog uses a separate, abbreviated player record. Read endpoints resolve
these metadata-only records to one verified statistics identity while keeping
the requested profile name and ID in the response.

`services/player_identity.py` checks all four career/scorecard tables before
using a fallback. A missing format alone never triggers a fallback. One
populated record with the exact same published ICC ID can supply the data;
otherwise, the reviewed links in `player_identity_snapshot.py` are checked
against both catalog IDs and names, data availability, and conflicting ICC IDs.
Already-populated records and ambiguous identities keep their own data.

No careers are added together, no database records are changed, and no provider
is contacted while serving a request. Bulk resolution uses a bounded number
of queries for player search. Profiles, batting/bowling, impact, affiliations,
matchups, and player analytics use the same resolver. The snapshot is an
importable Python dependency so it ships without the development data folders.

National-team affiliation is separate from a player's franchise. Career
searches must retain retired Full Member players even when their last stored
team is an IPL side. T20 views continue to show the franchise team.

The read-only audit on 23 December 2026 found 131 entirely empty records:
97 have one populated ICC-linked counterpart, and 26 more have reviewed
register/publisher links with provenance retained in the snapshot. All 123
resolve to existing data without duplicating totals.

Eight records still have no verified populated counterpart or orphan career/
scorecard rows: Sean Williams, NJA Smith, TO Wylie, Rahmat Shah, Usman Ghani,
Hashmatullah Shahidi, Najibullah Zadran, and Ibrahim Zadran. They require source
data backfill rather than identity repair. In particular, the catalog's
`S Williams` represents Solomon Williams of Sierra Leone, so it must not supply
Sean Williams's Zimbabwe statistics. Genuine missing data remains unavailable.
