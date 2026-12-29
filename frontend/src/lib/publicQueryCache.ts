import type { QueryClient, QueryKey } from '@tanstack/react-query'
import { getCatalogRevision, IMPACT_MODEL_VERSION, IMPACT_PRESENTATION_VERSION, RECENT_IMPACT_MODEL_VERSION, RECENT_APPEARANCE_VERSION, PLAYER_IDENTITY_VERSION, CAREER_SCOPE_VERSION, isHistoricalQuery } from './catalogCache.ts'

const STORAGE_KEY = 'crease-public-content-v2'
const SCHEMA_VERSION = 2
const MAX_AGE = 6 * 60 * 60 * 1000
const MAX_ENTRIES = 40
const MAX_BYTES = 750_000
type StorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>
interface Entry { key: QueryKey; data: unknown; updatedAt: number; revision: string | null }

function browserStorage(): StorageLike | null {
  try { return typeof localStorage === 'undefined' ? null : localStorage } catch { return null }
}

function cacheable(key: QueryKey): boolean {
  if (key[0] === 'search' || !isHistoricalQuery(key)) return false
  // Search terms and provider/live responses never enter the persistent cache.
  return !key.some(part => part && typeof part === 'object' && 'search' in part && part.search)
}

/** Restore public pages before React mounts; all normal freshness checks remain. */
export function setupPublicQueryCache(client: QueryClient, options: { storage?: StorageLike | null; now?: () => number } = {}) {
  const storage = options.storage === undefined ? browserStorage() : options.storage
  const now = options.now || Date.now
  const revisions = new Map<string, string | null>()
  let timer: ReturnType<typeof setTimeout> | undefined
  let idleTimer = false
  let disposed = false
  const cancelWrite = () => {
    if (timer === undefined) return
    if (idleTimer && typeof window !== 'undefined') window.cancelIdleCallback(timer)
    else clearTimeout(timer)
    timer = undefined
  }
  // Earlier snapshots contain scores from the retired impact methodology.
  try { storage?.removeItem('crease-public-content-v1') } catch { /* Optional cleanup. */ }
  try {
    const raw = storage?.getItem(STORAGE_KEY)
    if (raw && raw.length <= MAX_BYTES) {
      const snapshot = JSON.parse(raw)
      if (snapshot.version === SCHEMA_VERSION && snapshot.impactModel === IMPACT_MODEL_VERSION && snapshot.impactPresentation === IMPACT_PRESENTATION_VERSION && snapshot.recentImpactModel === RECENT_IMPACT_MODEL_VERSION && snapshot.recentAppearances === RECENT_APPEARANCE_VERSION && snapshot.playerIdentity === PLAYER_IDENTITY_VERSION && snapshot.careerScope === CAREER_SCOPE_VERSION && Array.isArray(snapshot.entries)) {
        for (const entry of snapshot.entries.slice(0, MAX_ENTRIES) as Entry[]) {
          if (!Array.isArray(entry.key) || !cacheable(entry.key) || entry.data == null
            || !Number.isFinite(entry.updatedAt) || entry.updatedAt > now()
            || now() - entry.updatedAt > MAX_AGE || entry.revision !== getCatalogRevision()) continue
          client.setQueryData(entry.key, entry.data, { updatedAt: entry.updatedAt })
        }
      }
    }
  } catch { /* A corrupt or unavailable cache must never block the application. */ }
  for (const query of client.getQueryCache().getAll()) revisions.set(query.queryHash, getCatalogRevision())

  const flush = () => {
    cancelWrite()
    if (!storage) return
    const entries: Entry[] = []
    let bytes = JSON.stringify({ version: SCHEMA_VERSION, impactModel: IMPACT_MODEL_VERSION, impactPresentation: IMPACT_PRESENTATION_VERSION, recentImpactModel: RECENT_IMPACT_MODEL_VERSION, recentAppearances: RECENT_APPEARANCE_VERSION, playerIdentity: PLAYER_IDENTITY_VERSION, careerScope: CAREER_SCOPE_VERSION, entries: [] }).length
    for (const query of client.getQueryCache().getAll().sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt)) {
      if (!cacheable(query.queryKey) || query.state.status !== 'success' || query.state.isInvalidated
        || now() - query.state.dataUpdatedAt > MAX_AGE || revisions.get(query.queryHash) !== getCatalogRevision()) continue
      const entry: Entry = { key: query.queryKey, data: query.state.data, updatedAt: query.state.dataUpdatedAt, revision: getCatalogRevision() }
      try {
        const size = JSON.stringify(entry).length
        if (size > 150_000 || bytes + size > MAX_BYTES) continue
        entries.push(entry)
        bytes += size + 1
        if (entries.length >= MAX_ENTRIES) break
      } catch { /* Skip non-JSON data from a future query. */ }
    }
    try {
      if (entries.length) storage.setItem(STORAGE_KEY, JSON.stringify({ version: SCHEMA_VERSION, impactModel: IMPACT_MODEL_VERSION, impactPresentation: IMPACT_PRESENTATION_VERSION, recentImpactModel: RECENT_IMPACT_MODEL_VERSION, recentAppearances: RECENT_APPEARANCE_VERSION, playerIdentity: PLAYER_IDENTITY_VERSION, careerScope: CAREER_SCOPE_VERSION, entries }))
      else storage.removeItem(STORAGE_KEY)
    } catch { /* Storage quotas/private mode leave normal network loading intact. */ }
  }
  const unsubscribe = client.getQueryCache().subscribe(event => {
    if (event.type === 'removed') revisions.delete(event.query.queryHash)
    if (event.type !== 'updated' || event.action.type !== 'success') return
    revisions.set(event.query.queryHash, getCatalogRevision())
    if (!disposed && timer === undefined) {
      // Serialize/write after the browser has painted the incoming content.
      idleTimer = typeof window !== 'undefined' && typeof window.requestIdleCallback === 'function'
      timer = idleTimer ? window.requestIdleCallback(flush, { timeout: 1500 }) : setTimeout(flush, 300)
    }
  })
  const hidden = () => { if (document.visibilityState === 'hidden') flush() }
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', hidden)
  if (typeof window !== 'undefined') window.addEventListener('pagehide', flush)
  return {
    flush,
    dispose: () => {
      disposed = true
      cancelWrite()
      unsubscribe()
      if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', hidden)
      if (typeof window !== 'undefined') window.removeEventListener('pagehide', flush)
    },
  }
}
