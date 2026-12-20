# Player technique metadata

`player_profiles.json` contains the reviewed ICC biography fields matched to
Crease player identities. The source is the public player catalog used by ICC's
own profile and search pages:

https://assets-icc.sportz.io/cricket/v2/player

This import contains batting style, bowling style, canonical role and ICC player
ID. It does not replace career totals, scorecards, player names or team links.
Missing source fields remain unknown. Unresolved namesakes are skipped.

Matching requires an exact catalog name or a Cricsheet Register alias. Recorded
national teams and franchises disambiguate namesakes. Generic surname aliases
are excluded, and the player's canonical national team is retained when older
scorecards contain a shared name from another country.

To refresh the reference against the database configured by `DATABASE_URL`:

```powershell
python scripts/backfill_player_profiles.py --refresh
```

Review the resulting JSON and coverage report, then apply it:

```powershell
python scripts/backfill_player_profiles.py --apply
```

Apply is idempotent, checks that each player identity still has the reviewed
name, and saves previous field values to the rollback file printed by the
command. Missing fields never overwrite an existing published value. The
import is transactional and uses batched updates to avoid one remote database
request per player.

The website serves these fields from its database, so opening a profile does
not make a request to ICC. The reference file is offline source material and
is excluded from the serverless bundle. Existing local SQLite catalogs acquire
the ICC identity column when the backend starts or this command runs.
