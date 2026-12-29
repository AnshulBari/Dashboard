const REVISION_STORAGE_KEY = 'crease-catalog-revision'
const configuredImpactModel = import.meta.env?.VITE_CAREER_IMPACT_MODEL
export const IMPACT_MODEL_VERSION = configuredImpactModel === 'v3' || configuredImpactModel === 'career-impact-v3'
  ? 'career-impact-v3' : 'career-impact-v4'
// Presentation eligibility is versioned separately from unchanged v4 arithmetic.
export const IMPACT_PRESENTATION_VERSION = 'published-primary-v1'
export const PLAYER_IDENTITY_VERSION = 'registry-splits-v3'
// Fixture classification changes response scope independently of score math.
export const CAREER_SCOPE_VERSION = 'full-member-opponents-v2'
const configuredRecentModel = import.meta.env?.VITE_RECENT_IMPACT_MODEL
export const RECENT_IMPACT_MODEL_VERSION = configuredRecentModel === 'v2' || configuredRecentModel === 'scorecard-impact-v2'
  ? 'scorecard-impact-v2' : 'recent-impact-v3'
// Played DNB lineup appearances change response counts without changing score math.
export const RECENT_APPEARANCE_VERSION = 'source-lineups-v1'
const IMPACT_ROOTS = new Set(['players', 'analytics', 'dashboard', 'rankings'])
const HISTORICAL_ROOTS = new Set([
  'players', 'teams', 'matches', 'venues', 'competitions', 'matchups',
  'analytics', 'rankings', 'dashboard', 'news', 'search',
])

function storedRevision(): string | null {
  try {
    const saved = localStorage.getItem(REVISION_STORAGE_KEY)
    if (saved) return saved
  } catch { /* Private browsing can disable persistent storage. */ }
  try {
    return sessionStorage.getItem(REVISION_STORAGE_KEY)
  } catch {
    return null
  }
}

let revision = storedRevision()

export function getCatalogRevision(): string | null {
  return revision
}

export function setCatalogRevision(value: string): void {
  revision = value
  try { localStorage.setItem(REVISION_STORAGE_KEY, value) } catch { /* Optional cache. */ }
  try {
    sessionStorage.setItem(REVISION_STORAGE_KEY, value)
  } catch { /* Cache versioning also works when browser storage is disabled. */ }
}

/** Share the initial version check without holding up live scores or polls. */
export function createCatalogBootstrap<T extends { catalog_revision?: string | null }>(
  requestStatus: () => Promise<T>,
  options: { timeoutMs?: number; getRevision?: () => string | null; setRevision?: (value: string) => void } = {},
) {
  const getRevision = options.getRevision || getCatalogRevision
  const saveRevision = options.setRevision || setCatalogRevision
  let inFlight: Promise<T> | undefined
  let gate: Promise<void> | undefined
  const status = () => {
    if (!inFlight) {
      const pending = Promise.resolve().then(requestStatus)
      inFlight = pending
      void pending.finally(() => { if (inFlight === pending) inFlight = undefined }).catch(() => {})
    }
    return inFlight
  }
  const ready = () => {
    if (getRevision()) return Promise.resolve()
    if (!gate) gate = new Promise<void>(resolve => {
      let expired = false
      const timer = setTimeout(() => { expired = true; resolve() }, options.timeoutMs ?? 1000)
      void status().then(result => {
        // A late status response must go through the normal query invalidation
        // path, so an unversioned response cannot overwrite newer content.
        if (!expired && !getRevision() && result.catalog_revision) saveRevision(result.catalog_revision)
      }).catch(() => {}).finally(() => { clearTimeout(timer); resolve() })
    })
    return gate
  }
  return { status, ready }
}

export function isHistoricalEndpoint(endpoint: string): boolean {
  const url = new URL(endpoint, 'https://crease.invalid')
  const segments = url.pathname.replace(/^\/api(?=\/|$)/, '').split('/').filter(Boolean)
  return isHistoricalQuery(segments) && !(segments[0] === 'rankings' && url.searchParams.get('source') === 'icc')
}

/** Refresh catalog queries without disturbing live scores or official rankings. */
export function isHistoricalQuery(queryKey: readonly unknown[]): boolean {
  const root = queryKey[0]
  if (root === 'catalog') return queryKey[1] === 'coverage' || queryKey[1] === 'recent-coverage'
  return typeof root === 'string' && HISTORICAL_ROOTS.has(root)
    && !(root === 'rankings' && queryKey[1] === 'icc')
}

export async function refreshHistoricalCatalog(queryClient: QueryClient, value: string): Promise<void> {
  setCatalogRevision(value)
  const filters = { predicate: (query: { queryKey: readonly unknown[] }) => isHistoricalQuery(query.queryKey) }
  // Initial requests with no data must be cancelled explicitly too, so an old
  // CDN response cannot win the race against a newly imported source revision.
  await queryClient.cancelQueries(filters)
  await queryClient.invalidateQueries({ ...filters, refetchType: 'active' })
}

/** Source and impact-model changes get fresh CDN entries without touching live/ICC data. */
export function withCatalogVersion(endpoint: string, value = revision): string {
  if (!endpoint.startsWith('/')) return endpoint
  const url = new URL(endpoint, 'https://crease.invalid')
  const path = url.pathname.replace(/^\/api(?=\/|$)/, '')
  const segments = path.split('/').filter(Boolean)
  if (!isHistoricalQuery(segments) || (segments[0] === 'rankings' && url.searchParams.get('source') === 'icc')) return endpoint
  // Methodology can change without a scorecard import. Version those responses
  // even when the first metadata request is unavailable or has no revision.
  const impact = IMPACT_ROOTS.has(segments[0])
  url.searchParams.set('player_identity', PLAYER_IDENTITY_VERSION)
  url.searchParams.set('career_scope', CAREER_SCOPE_VERSION)
  if (value) url.searchParams.set('catalog_version', value)
  if (impact) {
    url.searchParams.set('impact_model', IMPACT_MODEL_VERSION)
    url.searchParams.set('impact_presentation', IMPACT_PRESENTATION_VERSION)
    url.searchParams.set('recent_impact_model', RECENT_IMPACT_MODEL_VERSION)
  }
  const appearances = segments[0] === 'players'
    || (segments[0] === 'analytics' && segments[1] === 'players')
    || (segments[0] === 'dashboard' && segments[1] === 'summary')
    || segments[0] === 'rankings'
  if (appearances) url.searchParams.set('recent_appearances', RECENT_APPEARANCE_VERSION)
  return `${url.pathname}${url.search}${url.hash}`
}
import type { QueryClient } from '@tanstack/react-query'

