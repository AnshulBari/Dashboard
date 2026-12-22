# Profile primary skill

Player profiles retain the stored broad role (`batsman`, `bowler`,
`wicketkeeper`, `allrounder`) for existing filters. `primary_skill` and
`role_detail` add a presentation order without changing batting or bowling
totals, the impact model, or the database schema.

`player_roles_snapshot.py` contains exact published batting/bowling
allrounder positions from ESPN's public player JSON endpoint. The finite
review on 22 December 2026 checked 22 current Full Member allrounder identities;
ten supplied a subtype. Identities are joined through the reviewed ICC profile
and exact Cricsheet Register ESPN ID. Generic or unavailable upstream positions
are omitted. Source URLs and check time are retained. The snapshot is an explicit
Python dependency so it is bundled even when deployment excludes data folders.
No profile request calls an external provider.

Published explicit subtypes take precedence. For remaining broad allrounders,
at least five valid batting positions from completed, non-future catalog
innings supply a fallback: average position 1–6 is batting first, above six is
bowling first. The evidence spans all formats and the whole catalog career;
changing the format or recent performance cannot change the role. Old aliases
sharing the exact reviewed ICC identity contribute the same career evidence;
duplicate innings are counted once. Missing or
insufficient evidence keeps the generic All-rounder label and a null primary
skill. This estimate carries `role_source: catalog` and no publisher URL.

`role_source` distinguishes published metadata, catalog batting-order
classification, and a legacy stored broad role (`catalog_role`). The role's
publisher URL is separate from the ICC technique metadata URL. Upstream
imports preserve newly published subtypes as `role_detail` in reviewed
references while keeping the broad `role` compatible with existing filters.
