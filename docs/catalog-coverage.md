# Catalog coverage audit

The public `/coverage` page and `/api/catalog/coverage` endpoint distinguish:

- Catalog matches and matches with innings, batting and bowling scorecards.
- Published source files in the audited scope that are missing or need repair.
- Per-format date ranges and year totals.
- Major tournament editions, including editions completely absent from the
  catalog when an ODI World Cup reference is available.
- Recorded innings totals that do not reconcile with batting/bowling cards and
  extras. These are review flags, not automatic grounds to alter player totals.

Counts matching a reference are not a claim of identity or complete accuracy.
Scheduled fixtures and statistical matches differ when games have no play.
The checked-in ODI World Cup aggregate reference provides a denominator; other
tournaments remain unverified against a complete independent fixture list.
World Test Championship edition entries represent finals, not entire cycles.

## Inventory provenance and limits

`backend/data/coverage_inventory.json` contains compact source match metadata and
archive hashes, not deliveries. The audited scope is men's internationals
between two of the 12 Test-playing nations, plus IPL. Catalog counts include
older associate-nation records too, so catalog counts can exceed source counts.

This audit uses the retained official format archives. Fresh downloads returned
verification pages; they were rejected rather than parsed as data. The report
explicitly discloses that later releases may not be in this inventory. Cricsheet
also withholds some matches and has incomplete historical coverage:
[coverage](https://cricsheet.org/coverage/), [downloads](https://cricsheet.org/downloads/).

Reproduce the retained inventory with:

```powershell
python scripts/audit_catalog_coverage.py --retained
```

Use `--download` for a new inventory only when all archives download and validate
successfully. Partial downloads do not replace the packaged inventory.

## Safe corrections

`scripts/reconcile_competition_aliases.py` previews the historical men's T20 World
Cup aliases before `--apply`. It relinks existing matches and merges edition
statistics; it does not create duplicate matches or change career baselines.
It is idempotent, transactional, uses the ingestion advisory lock, and bumps the
catalog revision after a change so cached tournament pages refresh.

`scripts/reconcile_innings_extras.py` previews legacy extras repairs before
`--apply`. It writes only extras fields when the source innings total equals the
catalog total, source batting runs plus extras reconcile, and catalog bowling
runs plus uncharged extras reconcile. It never changes batting/bowling rows or
career baselines. Ambiguous rows remain untouched. Temporary staging data is
deleted on transaction completion. Source files stay offline.

`--include-penalties` permits a recorded total to change only when the discrepancy
is exactly the source's explicitly awarded penalty runs and the batting and
bowling components independently reconcile to the corrected total. Affected
team, venue and season summaries are then recalculated. The shared innings
generator now includes source penalty runs exactly once, preventing recurrence.

Both scripts use the existing `.env` database configuration and default to
rollback. Do not print credentials or attach environment files to audit reports.
