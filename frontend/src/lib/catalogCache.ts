const REVISION_STORAGE_KEY = 'crease-catalog-revision'
const HISTORICAL_ROOTS = new Set([
  'players', 'teams', 'matches', 'venues', 'competitions', 'matchups',
  'analytics', 'rankings', 'dashboard', 'news', 'search',
])

function storedRevision(): string | null {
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
  try {
    sessionStorage.setItem(REVISION_STORAGE_KEY, value)
  } catch { /* Cache versioning also works when browser storage is disabled. */ }
}

/** Refresh catalog queries without disturbing live scores or official rankings. */
export function isHistoricalQuery(queryKey: readonly unknown[]): boolean {
  const root = queryKey[0]
  if (root === 'catalog') return queryKey[1] === 'coverage'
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

/** A new source revision gets a fresh CDN cache entry without purging live data. */
export function withCatalogVersion(endpoint: string, value = revision): string {
  if (!value || !endpoint.startsWith('/')) return endpoint
  const url = new URL(endpoint, 'https://crease.invalid')
  const path = url.pathname.replace(/^\/api(?=\/|$)/, '')
  const segments = path.split('/').filter(Boolean)
  if (!isHistoricalQuery(segments)) return endpoint
  url.searchParams.set('catalog_version', value)
  return `${url.pathname}${url.search}${url.hash}`
}
import type { QueryClient } from '@tanstack/react-query'

