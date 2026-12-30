# Security review - 30 December 2026

This review covered the Crease API, browser application, dependency manifests,
Vercel response policy and connected catalog database. It found and fixed a
database permission gap, public cache/provider bypasses, exposed operator
profiling, unsafe URL handling and vulnerable dependency versions. It was a
defensive source/configuration review with bounded verification, not a
penetration test or an incident investigation.

## Findings and changes

| Priority | Finding | Remediation |
| --- | --- | --- |
| High | Eight public catalog tables had row-level security disabled and browser roles had write privileges. Browser-readable owner-executed views could also expose protected base tables. | Enabled RLS on all 35 owner-controlled public tables; removed PUBLIC, anon and authenticated privileges on the 35 tables and two views, plus their creator's future table/sequence defaults. Trusted server privileges remain intact. |
| Medium | Anyone could invoke query profiling and obtain internal timing/query diagnostics. | Require the existing operator bearer secret before opening a database session; validate IDs/formats, hide the route from OpenAPI and prohibit shared caching of all outcomes. |
| Medium | Public refresh parameters and arbitrary live match IDs could bypass provider caching or create unbounded per-ID work. | Use the existing shared budgeted live snapshot for list/detail/legacy routes, bound IDs and job cursors, reject unsupported ranking inputs and ignore public forced-refresh hints. Detail fields unavailable in the summary remain null. |
| Medium | Provider exception text could disclose credentials or internal hostnames. | Return a generic public error and log only the exception class on the affected live-score paths. |
| Defense in depth | Provider-controlled source/suggestion URLs and embedded-frame messages needed stricter boundaries. | Allow only HTTP(S) source links without credentials and UUID catalog navigation paths; validate frame origin, sender and finite height; sandbox the cross-origin widget. |
| Defense in depth | Browser isolation/CSP headers were missing; CORS allowed credentialed writes. | Add CSP, anti-framing, nosniff, referrer and permissions policies, and same-origin opener isolation; constrain browser CORS to uncredentialed reads. Authorization-bearing/internal responses are private/no-store, including CDN directives. |
| Dependencies | The previous npm tree contained seven affected packages; the old local Python production closure had eight distinct known advisories. | Update Vite, React Router and transitive npm packages; raise Python security floors and validate an isolated patched runtime. Update optional pipeline/image-tool floors separately. |

The browser uses same-origin FastAPI endpoints; it does not require direct
Supabase REST privileges. RLS is not forced on the trusted catalog owner. Public
extension functions were not broadly revoked. The applied migration is
[20261230_server_only_catalog_permissions.sql](../../database/migrations/20261230_server_only_catalog_permissions.sql);
the [operator script](../../scripts/harden_catalog_permissions.py) audits by
default and supports transactional rehearsal or application with a permission
backup and row-count checks. Fresh schema bootstrap includes the same policy.

The production migration committed at 03:54 UTC. Every table's row count was
unchanged. Read-only role checks confirmed both anon and authenticated were
denied raw scorecard SELECT, summary-view SELECT and an EXPLAIN-only write.
A temporary savepoint-only probe confirmed future tables do not inherit browser
grants. The backend health, coverage and real player-profile reads remained
available after application.

## Validation

- 740 backend regression tests passed in the patched project `.venv`, including
  authentication ordering, provider budget limits, redaction, cache isolation,
  CORS and security headers. The selected suite avoids obsolete legacy tests
  that connect directly to production or depend on retired ball-by-ball data.
- 60 frontend checks and the TypeScript/Vite production build passed.
- `npm audit` reported zero known findings for both the complete lockfile and
  production-only tree. The resolved Python production requirements and the
  installed project `.venv` also returned zero known findings with `pip-audit`.
- Chrome checks at 393 x 852 and 1440 x 900 covered navigation, local assets,
  fonts, sandbox attributes, protected-route denial, invalid input handling and
  CSP rejection of a harmless inline-script canary. No unexpected CSP violations,
  first-party asset failures, overflow or page errors were observed.
- Real PostgreSQL profile/search checks passed on both sizes for the independent
  Usman Khan and Jansen identities, format switching and recent verified lineup
  appearances. This checks the upgraded runtime beyond SQLite unit tests.
- The compiled application was checked against locally available server-secret
  values: no matches. Tracked files and sensitive historical filenames showed
  no real credentials; documented placeholders and a deliberate error-redaction
  test fixture were excluded from the finding count.
- An independent read-only source review found no blocking issue in the fixes.

The first production verification caught missing static response headers even
though the gateway configuration listed them. The frontend service now owns
the security and asset-cache header rules, so they apply after service routing,
with an explicit homepage match alongside the nested-route rule.
The API independently sets its response headers in ASGI middleware. Deployment
checks must inspect real responses, rather than accepting configuration alone.

Detailed machine-readable audit and database verification artifacts are retained
locally under ignored `data/processed/security-*` and
`data/processed/dependency-audit-*` paths. Permission backups stay local; do not
publish environment files, credential values or raw connection diagnostics.

## Remaining limits and maintenance

One low-severity optional Pillow advisory,
[GHSA-rr9w-vmjp-9cg9](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9),
remains in the offline image/analysis dependency resolution. The affected
`ImageMath` integer operations are unused by this repository, and Pillow is not
part of the deployed API or browser runtime. The publisher identifies 13.1.0 as
fixed, but that release was not available on PyPI at review time. The finding is
recorded rather than suppressed; upgrade and re-audit when the patch publishes.

Optional Spark/PyArrow tooling was checked through dependency resolution and
publisher advisories, without executing the full Spark pipeline or scanning its
bundled JVM/native libraries. Optional environments must reinstall their updated
manifests to receive the fixes. The machine's shared/global Python environment
was not modified; use the patched project `.venv` for local work.

Audits describe known advisories at this date, not a guarantee of security.
Production still relies on trusted server credentials and the platform's traffic
protection; no credential rotation or investigation of past access is implied by
this review. Re-run dependency audits after updates. New external API origins
must be explicitly reflected in CSP; do not replace the same-origin policy with
a wildcard to work around configuration errors.

Publisher references:

- [Vite advisory](https://github.com/vitejs/vite/security/advisories/GHSA-p4f5-76q4-ffq7)
- [React Router advisory](https://github.com/remix-run/react-router/security/advisories/GHSA-x8j4-g9rr-8j87)
- [Apache Arrow advisories](https://security.apache.org/projects/arrow/)
- [Apache Spark advisories](https://security.apache.org/projects/spark/)
- [Supabase row-level security](https://supabase.com/docs/guides/database/postgres/row-level-security)
- [PostgreSQL default privileges](https://www.postgresql.org/docs/current/sql-alterdefaultprivileges.html)
