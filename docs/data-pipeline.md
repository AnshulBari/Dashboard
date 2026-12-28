# Data Pipeline

## Completed scorecard pilot

Use the incremental importer to preview a Cricsheet ZIP or one or more numbered
Cricsheet JSON files against an existing SQLite catalog. For the first write run,
use a disposable catalog copy created with SQLite's backup command.

```bash
python -m data_pipeline.ingestion.completed_scorecards --database path/to/catalog-copy.db path/to/matches.zip
python -m data_pipeline.ingestion.completed_scorecards --apply --database path/to/catalog-copy.db path/to/matches.zip
```

The importer covers men's official internationals involving at least one ICC
Full Member and IPL. Associate opponents are included; associate-only matches,
women's matches and other domestic competitions remain outside this scope.
It writes match results, innings, batting and bowling cards, and available
lineups. It records the source revision and fingerprint. Replays are skipped;
newer revisions replace scorecards imported by this tool. Existing catalog
matches are reported as `existing_catalog` and left for a separate baseline
reconciliation. Player IDs are linked using existing Cricsheet mappings or
exact names before creating a new identity. Ambiguous matches or players
are reported for review.

With no `--apply`, all changes are rolled back. With `--apply`, valid matches
commit even if other matches need review. Review cases print the source match
ID to stderr and return exit code 2.

Career batting and bowling totals and team results and scoring averages are
updated in the same transaction as the scorecard. The importer captures each
affected player's pre-import career baseline and adds only contributions from
its tracked matches. It recalculates those contributions after a correction,
including career bests and players removed from a lineup. Team results and
scoring averages are recalculated from completed catalog matches. The first
run also incorporates any matches imported using the earlier scorecard-only
pilot.

After each changed batch, rolling player statistics, Impact Score cohorts,
venue summaries and competition-season leaderboards are refreshed from compact
scorecards in the same transaction. Super overs are excluded from career and
season aggregates; all regulation Test innings are retained. Impact Score keeps
its historical contextual components. Delivery-dependent phase and head-to-head
metrics retain their archived coverage, which is disclosed by the catalog status.
Rolling windows and Impact cohorts also advance once per UTC day on a successful
scheduled source check, even when that archive contains no newly imported match.
Avoid running the full-history analytics rebuild against the same pilot copy.
A rebuild that already includes pilot matches requires a new reconciled baseline
to avoid counting those matches twice.

## Production scheduling

The scheduled importer runs in the Tokyo FastAPI deployment and writes to
Supabase Postgres. Apply `20261215_scorecard_scheduling.sql` and then
`20261216_scorecard_automation.sql` from `database/migrations/` before deploying
code that uses the tracking tables. Set `SCORECARD_JOB_SECRET` in Vercel Production and store the
same value as `crease_completed_scorecards_token` in Supabase Vault.

Send an authenticated POST to
`/api/internal/completed-scorecards?dry_run=true` before enabling the schedule.
The preview fetches and validates the real archive, runs the import in a
transaction, and rolls it back, including any review records. It does not update
the scheduler's checkpoint, run history or public success timestamp. Check the
response and review any flagged matches. Non-ZIP responses are rejected; applied
runs record source failures without changing catalog data.

Enable Supabase Cron and pg_net, then apply
`database/schedule_completed_scorecards.sql` after a successful preview.
It updates the existing named job in place to run every 15 minutes. Check both the scheduler history and the
HTTP response or Vercel log, since a successful scheduler run can still
enqueue an HTTP request that fails. Disable this job with
`SELECT cron.unschedule('crease-completed-scorecards');`.
The rolling archive covers recent releases. A multi-month backfill is a
separate, reviewed import.

Each scheduled call handles at most 20 eligible matches, with a 55-second soft
processing budget before final aggregate refresh. A private checkpoint resumes
at the next batch and resets after the archive is exhausted. Scorecards,
aggregates, analytics-version markers and the checkpoint commit together. An
advisory transaction lock prevents concurrent writers. Interrupted runs are
marked failed by the next invocation; idempotency makes retries safe.

Source or database failures back off from 15 minutes to a maximum of six hours.
Rejected individual scorecards use per-match savepoints and remain in a durable
review table. Unchanged rejected content retries at most four times; a different
source fingerprint immediately becomes eligible again. Rejections do not stop
valid matches in the batch or disappear when the rolling archive expires.
Applied run history is retained for 30 days. Inspect it without reading Vault:

```sql
SELECT started_at, finished_at, status, counts, error_code
FROM crease_ingest.scorecard_job_runs ORDER BY started_at DESC LIMIT 20;
SELECT external_id, attempts, reason, next_retry_at
FROM crease_ingest.scorecard_import_reviews WHERE resolved_at IS NULL;
```

`GET /api/catalog/status` exposes aggregate freshness and coverage only. A
successful check is distinct from a new data publication. A catalog revision
changes only when scorecards or derived statistics change. The frontend uses it
to invalidate active historical queries and use a fresh edge-cache key; live
scores and ICC rankings keep their independent caches. Status checks happen
every five minutes while the site is in use. Historical careers and advanced
ball-by-ball metrics can have incomplete coverage, and source publication can
lag behind a match finishing.

## Catching up the rolling 18-month window

Apply `database/migrations/20261227_recent_source_manifest.sql` before deploying
the source coverage indicator. The manifest retains fixture metadata and source
fingerprints, without deliveries. `checked_at` records acquisition freshness;
`updated_at` changes only with source content, status or metadata, so unchanged
checks do not invalidate every historical cache. Public leaderboard responses
include a bounded coverage check, also available at `/api/catalog/recent-coverage`.
Completeness is relative to indexed published sources, never a claim that the
source has published every official match. Held identities remain visible as a
separate coverage limitation even when their original physical cards reconcile.

The authenticated endpoint accepts `backfill=true` to scan the annual men's
archives intersecting the last 18 calendar months. Preview with
`dry_run=true&backfill=true`, then apply with `backfill=true`. Its separate durable
checkpoint resumes subsequent calls; an explicit `start_after=YYYY:ID` selects a
returned checkpoint. `YYYY:0` starts the next archive. Continue until
`counts.next_after` is absent. Each call scans at most 200 eligible fixtures with
a 45-second soft processing budget. New-card analytics are published in one
final window sweep; corrections retain immediate refresh of their previous
venue/season scopes. Explicit backfills allow 60 seconds per SQL statement;
regular polling retains its 12-second SQL budget and existing IPL scope.

For a reviewed international-only offline backfill, use
`scripts/backfill_recent_scorecards.py`. It audits retained annual archives
against a read-only catalog export, checks source row counts and totals, and
preflights registry identities. `--preview-import` executes a bounded rollback
preview. `--apply --backup PATH --apply-manifest` requires a nonempty backup and
adds only genuinely absent, unambiguous matches. An optional `--cursor PATH`
binds progress to the exact source digests and calendar window. Existing catalog
matches are never enrolled into legacy career deltas by this tool. Reviewed
classification exclusions and unresolved composite identities remain protected.

## Shared live feed

The website defaults to a free embedded Cricket Pulse Live feed, documented in
[live scores](live-scores.md). The shared backend API below is an optional native
provider, enabled with `VITE_LIVE_SCORE_SOURCE=cricketdata` on the frontend.

The current-matches route shares its last successful response in
`crease_ingest.live_snapshot`. Apply
`database/migrations/20261215_shared_live_snapshot.sql` before deploying.
Set `CRICKETDATA_API_KEY` in Vercel Production to connect the provider.
`CRICKETDATA_DAILY_BUDGET` controls the shared current-matches request budget,
with a default of 80 per UTC day. That default allows occasional free-plan
refreshes. A value of 1800 suits a 2000-request/day plan and allows a refresh
approximately once per minute. Match-detail API calls consume additional
provider requests. Validate actual provider quota and latency before
increasing the configured budget.

Concurrent instances share a database lock and snapshot. A failed provider
refresh keeps the previous scores and marks the response stale. The page shows
the last refresh time, and hidden browser tabs stop polling.

## Overview

The data pipeline is the core data engineering component of the Cricket Intelligence Platform. It transforms raw Cricsheet match data into precomputed analytical datasets stored in SQLite (local development) or PostgreSQL (production).

## Pipeline Architecture

```
┌─────────────┐    ┌─────────────┐    ┌─────────────┐    ┌─────────────┐
│   INGEST    │───▶│    READ     │───▶│  VALIDATE   │───▶│   RESOLVE   │
│  Download   │    │  Parse JSON │    │  Quality    │    │  Entities   │
│  Extract    │    │  Flatten    │    │  Checks     │    │  UUIDs      │
└─────────────┘    └─────────────┘    └─────────────┘    └─────────────┘
                                                                │
                                                               ▼
┌─────────────┐    ┌─────────────┐    ┌─────────────┐    ┌─────────────┐
│   REPORT    │◀───│   WRITE     │◀───│  COMPUTE    │◀───│   WRITE     │
│  Summary    │    │  Analytics  │    │  Analytics  │    │  Core Data  │
│  Statistics │    │  to DB      │    │  Stats      │    │  to DB      │
└─────────────┘    └─────────────┘    └─────────────┘    └─────────────┘
```

## Stage Details

### Stage 1: INGEST

**Module:** `ingestion/cricsheet.py`

Downloads compressed ZIP files from Cricsheet and extracts individual JSON match files.

```python
CRICSHEET_MATCHES = {
    "t20i": "https://cricsheet.org/downloads/t20i_json.zip",
    "odi": "https://cricsheet.org/downloads/odi_json.zip",
    "test": "https://cricsheet.org/downloads/test_json.zip",
    "ipl": "https://cricsheet.org/downloads/ipl_json.zip",
}
```

**Features:**
- MD5 checksum verification (avoids re-downloading unchanged files)
- Progress logging
- Automatic extraction to `data/raw/{format}/`

**Output:** Directory of JSON files (one per match)

### Stage 2: READ

**Module:** `pipeline/reader.py`

Reads each JSON file and flattens the nested structure into a DataFrame with **one row per delivery**.

**Input:** `data/raw/{format}/*.json` (one file per match)

**Output:** DataFrame with columns:
- Match context: `match_id`, `match_date`, `format`, `venue`, `team_a`, `team_b`
- Delivery context: `batting_team`, `bowling_team`, `innings_number`, `over_number`, `ball_in_over`
- Delivery details: `batter`, `bowler`, `non_striker`, `runs_batter`, `runs_total`
- Wicket info: `is_wicket`, `wicket_type`, `dismissed_player`
- Event info: `event_name`, `competition`

### Stage 3: VALIDATE

**Module:** `pipeline/run.py` (validate method)

Checks data quality and filters out invalid records.

**Validation rules:**
- Batter must not be null
- Bowler must not be null
- Runs cannot be negative
- Over number must be 0–100
- Ball in over must be 1–9

**Output:** Validated DataFrame + rejection statistics

### Stage 4: RESOLVE

**Module:** `pipeline/db_manager.py` (discover_entities method)

Discovers all unique entities from the raw data and creates/resolves their UUIDs.

**Entity resolution process:**

1. **Teams** — Extract unique team names, normalize to canonical names using hardcoded mapping
2. **Venues** — Extract unique venue names with city information
3. **Players** — Extract unique player names from batter/bowler/non-striker/dismissed columns
4. **Role Inference** — Players who bowl 30+ balls are classified as bowlers/allrounders; others default to batsman
5. **Competitions** — Extract event names from match metadata

**Output:** Entity ID caches (`name → UUID` mappings)

### Stage 5: WRITE (Core Data)

**Module:** `pipeline/db_manager.py` (write_matches, write_innings, write_deliveries_batch methods)

Writes core entity data to the database in dependency order:

1. **Matches** — One row per match with FKs to teams, venue, competition
2. **Innings** — One row per innings with FKs to match and teams
3. **Deliveries** — One row per delivery with FKs to innings, match, and players

**Key design decisions:**
- Uses dialect-appropriate idempotent inserts:
  - SQLite: `INSERT OR IGNORE`
  - PostgreSQL: `INSERT ... ON CONFLICT DO NOTHING`
- Foreign keys reference UUIDs, not display names
- Deliveries are written in batches of 5,000 for efficiency
- Empty string player lookups are treated as NULL (to satisfy FK constraints)

### Stage 6: COMPUTE

**Module:** `pipeline/analytics.py`

Computes all analytical statistics from delivery-level data. See [Analytics Methodology](analytics.md) for formulas.

**Computed tables:**
- `player_batting_stats` — Career and phase-specific batting statistics
- `player_bowling_stats` — Career and phase-specific bowling statistics
- `player_form` — Unified role-aware Impact Score (0–100; legacy physical table name)
- `team_performance` — Win rates, strength scores, phase performance
- `venue_stats` — Average scores, phase-wise statistics, pace/spin distribution
- `batter_bowler_matchups` — Head-to-head batter vs bowler statistics

### Stage 7: WRITE (Analytics)

**Module:** `pipeline/db_manager.py` (write_analytics_table method)

Writes computed analytics to the database:
- **SQLite:** `DELETE FROM table` (truncate)
- **PostgreSQL:** `TRUNCATE TABLE ... RESTART IDENTITY CASCADE`
- Maps player/team/venue names to UUIDs for foreign keys
- Inserts new analytics rows

### Stage 8: REPORT

**Module:** `pipeline/run.py`

Prints summary statistics:
- Matches processed
- Deliveries processed
- Entities discovered
- Processing time
- Database table counts

## Running the Pipeline

### Basic Usage

```bash
# Process 200 IPL matches (quick test)
python -m data_pipeline.pipeline.run --format ipl --sample 200

# Process ALL IPL matches
python -m data_pipeline.pipeline.run --format ipl

# Process T20I international matches
python -m data_pipeline.pipeline.run --format t20i

# Force re-download
python -m data_pipeline.pipeline.run --format ipl --force
```

### Command Line Arguments

| Argument | Default | Description |
|----------|---------|-------------|
| `--format` | `ipl` | Cricket format: ipl, t20i, odi, test, all |
| `--sample` | None | Limit number of matches (for testing) |
| `--force` | False | Force re-download even if data exists |
| `--database-url` | None | Override DATABASE_URL environment variable |

### Output

After running, the pipeline creates:
- `data/raw/{format}/` — Extracted JSON match files
- `data/cricket_intelligence.db` (SQLite) or populates PostgreSQL tables

## Database Support

The pipeline supports both SQLite and PostgreSQL, auto-detected from `DATABASE_URL`:

| Feature | SQLite | PostgreSQL |
|---------|--------|------------|
| Insert (idempotent) | `INSERT OR IGNORE` | `INSERT ... ON CONFLICT DO NOTHING` |
| Truncate analytics | `DELETE FROM table` | `TRUNCATE TABLE ... RESTART IDENTITY CASCADE` |
| Schema creation | `_create_sqlite_schema()` (setup.py) | `database/schema.sql` |
| UUID storage | TEXT column | Native UUID type |
| Connection | File path | Network URL (Supabase pooler) |

### Writing to PostgreSQL directly

```bash
DATABASE_URL="postgresql://postgres.<ref>:<password>@<host>:5432/postgres" \
  python -m data_pipeline.pipeline.run --format ipl --sample 200
```

### Migrating from SQLite to PostgreSQL

A separate migration tool transfers data from an existing SQLite database to PostgreSQL:

```bash
python migrate_sqlite_to_pg.py
```

See the [Deployment Guide](deployment.md) for details.

## Data Quality

The pipeline includes data quality checks at multiple stages:

1. **Ingestion** — Checksum verification, file format validation
2. **Read** — JSON parsing error handling (malformed files are skipped)
3. **Validate** — Null checks, range checks, consistency checks
4. **Write** — Foreign key constraint enforcement (invalid FKs → NULL)
5. **Report** — Rejection statistics, duplicate detection

### Validation rules

| Check | Rule | Action on failure |
|-------|------|-------------------|
| Null batter | `batter IS NOT NULL` | Reject delivery |
| Null bowler | `bowler IS NOT NULL` | Reject delivery |
| Negative runs | `runs_batter >= 0` | Reject delivery |
| Over range | `over_number BETWEEN 0 AND 100` | Reject delivery |
| Ball range | `ball_in_over BETWEEN 1 AND 9` | Reject delivery |
| Unknown player | Player name not in resolution cache | Skip (FK set to NULL) |
| Unknown team | Team name not in resolution cache | Skip (FK set to NULL) |

## Idempotency

The pipeline is designed to be safely re-runnable:

- **Core entities** use idempotent inserts — duplicates are silently skipped
- **Analytical tables** are truncated before writing — always reflect the latest computation
- **Match data** uses `external_id` UNIQUE constraint — prevents duplicate matches
- **UUID-based entity resolution** — the same player is never created twice

## Scaling Considerations

### Current (pandas)

| Dataset | Matches | Deliveries | Time |
|---------|---------|-----------|------|
| Full IPL | 1,243 | ~296K | ~5min |
| Full IPL | 1,243 | ~350K | ~10min |
| Full T20I | ~2,000 | ~600K | ~20min |
| Full ODI | ~2,500 | ~1.4M | ~40min |
| Full Test | ~1,200 | ~2.4M | ~60min |

Memory usage: ~500 MB peak for full IPL.

### Future (PySpark)

Reference implementation exists in `data_pipeline/spark/`:
- Requires Java 8–17 (or Java 17+ with PySpark 4.x)
- Can handle millions of deliveries in distributed mode
- Same analytical algorithms, distributed execution
- Activate when data volumes exceed pandas memory capacity

## Troubleshooting

### "No JSON files found"

- Ensure the pipeline has internet access to download from Cricsheet
- Check that `data/raw/{format}/` directory exists after download
- Try `--force` to re-download

### "FOREIGN KEY constraint failed"

- Usually means a player name wasn't discovered during entity resolution
- The pipeline logs all discovered entities — check for name mismatches
- In PostgreSQL, verify the schema was applied correctly

### "Memory error"

- For very large datasets, increase available RAM or use `--sample` to limit
- Consider switching to the PySpark implementation

### PostgreSQL connection failures

- Verify `DATABASE_URL` is correct in `.env`
- Supabase passwords with `[` or `]` must be URL-encoded (`%5B`, `%5D`)
- Wait 60 seconds if Supabase circuit breaker triggers (too many failed auth attempts)
- Use the Session pooler (port 5432) for reliable connections
