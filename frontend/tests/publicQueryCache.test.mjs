import assert from 'node:assert/strict'
import test from 'node:test'
import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { setupPublicQueryCache } from '../src/lib/publicQueryCache.ts'
import { CAREER_SCOPE_VERSION, IMPACT_MODEL_VERSION, IMPACT_PRESENTATION_VERSION, PLAYER_IDENTITY_VERSION, RECENT_APPEARANCE_VERSION, RECENT_IMPACT_MODEL_VERSION, setCatalogRevision } from '../src/lib/catalogCache.ts'

function storage() {
  const data = new Map()
  return { getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, value), removeItem: key => data.delete(key) }
}
const client = () => new QueryClient({ defaultOptions: { queries: { staleTime: 300000, retry: false, gcTime: Infinity } } })

test('reopening a previously viewed page restores data before observers and avoids a fresh network request', async () => {
  setCatalogRevision('revision-a')
  const saved = storage(), first = client(), firstCache = setupPublicQueryCache(first, { storage: saved })
  const key = ['players', 'detail', 'kohli', 'ODI']
  first.setQueryData(key, { runs: 1234 })
  firstCache.flush(); firstCache.dispose(); first.clear()
  const reopened = client(), cache = setupPublicQueryCache(reopened, { storage: saved })
  assert.deepEqual(reopened.getQueryData(key), { runs: 1234 })
  let requests = 0
  const observer = new QueryObserver(reopened, { queryKey: key, queryFn: async () => { requests++; return { runs: 9999 } } })
  const stop = observer.subscribe(() => {})
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(requests, 0)
  stop(); cache.dispose(); reopened.clear()
})

test('old methodology snapshots never hydrate after an upgrade even when the source revision is unchanged', () => {
  setCatalogRevision('unchanged-source')
  const key = ['players', 'detail', 'kohli', 'ODI']
  const entry = { key, data: { impact_score: 69 }, updatedAt: Date.now(), revision: 'unchanged-source' }
  for (const [storageKey, snapshot] of [
    ['crease-public-content-v1', { version: 1, entries: [entry] }],
    ['crease-public-content-v2', { version: 1, entries: [entry] }],
    ['crease-public-content-v2', { version: 2, impactModel: 'career-impact-v2', entries: [entry] }],
    ['crease-public-content-v2', { version: 2, impactModel: IMPACT_MODEL_VERSION, entries: [entry] }],
    ['crease-public-content-v2', { version: 2, impactModel: IMPACT_MODEL_VERSION, impactPresentation: 'published-primary-v1', recentImpactModel: 'scorecard-impact-v2', entries: [entry] }],
    ['crease-public-content-v2', { version: 2, impactModel: IMPACT_MODEL_VERSION, impactPresentation: 'published-primary-v1', recentImpactModel: 'recent-impact-v3', playerIdentity: 'initials-v0', entries: [entry] }],
  ]) {
    const saved = storage(), queries = client()
    saved.setItem(storageKey, JSON.stringify(snapshot))
    const watcher = setupPublicQueryCache(queries, { storage: saved })
    assert.equal(queries.getQueryData(key), undefined)
    assert.equal(saved.getItem('crease-public-content-v1'), null)
    queries.setQueryData(key, { impact_score: 85 })
    watcher.flush()
    const published = JSON.parse(saved.getItem('crease-public-content-v2'))
    assert.equal(published.version, 2)
    assert.equal(published.impactModel, IMPACT_MODEL_VERSION)
    watcher.dispose(); queries.clear()
  }
})

test('unreviewed fixture snapshots never hydrate when score math and source revision are unchanged', () => {
  setCatalogRevision('same-source')
  const key = ['players', 'detail', 'p1', 'T20I']
  for (const oldScope of [undefined, 'unreviewed-fixtures-v0']) {
    const saved = storage(), queries = client()
    saved.setItem('crease-public-content-v2', JSON.stringify({
      version: 2, impactModel: IMPACT_MODEL_VERSION, impactPresentation: IMPACT_PRESENTATION_VERSION,
      recentImpactModel: RECENT_IMPACT_MODEL_VERSION, playerIdentity: PLAYER_IDENTITY_VERSION,
      recentAppearances: RECENT_APPEARANCE_VERSION,
      careerScope: oldScope, entries: [{ key, data: { runs: 99 }, updatedAt: Date.now(), revision: 'same-source' }],
    }))
    const cache = setupPublicQueryCache(queries, { storage: saved })
    assert.equal(queries.getQueryData(key), undefined)
    queries.setQueryData(key, { runs: null, scope_note: 'Excluded non-international fixtures.' })
    cache.flush()
    assert.equal(JSON.parse(saved.getItem('crease-public-content-v2')).careerScope, CAREER_SCOPE_VERSION)
    cache.dispose(); queries.clear()
  }
})

test('old appearance counts never hydrate after a code fix with unchanged source and methodology versions', () => {
  setCatalogRevision('same-source')
  const key = ['players', 'list', { format: 'T20I', recent_only: true }]
  for (const oldAppearances of [undefined, 'batting-bowling-only-v0']) {
    const saved = storage(), queries = client()
    saved.setItem('crease-public-content-v2', JSON.stringify({
      version: 2, impactModel: IMPACT_MODEL_VERSION, impactPresentation: IMPACT_PRESENTATION_VERSION,
      recentImpactModel: RECENT_IMPACT_MODEL_VERSION, playerIdentity: PLAYER_IDENTITY_VERSION,
      careerScope: CAREER_SCOPE_VERSION, recentAppearances: oldAppearances,
      entries: [{ key, data: { matches: 17, runs: 252 }, updatedAt: Date.now(), revision: 'same-source' }],
    }))
    const cache = setupPublicQueryCache(queries, { storage: saved })
    assert.equal(queries.getQueryData(key), undefined)
    queries.setQueryData(key, { matches: 20, runs: 252 })
    cache.flush()
    const published = JSON.parse(saved.getItem('crease-public-content-v2'))
    assert.equal(published.recentAppearances, RECENT_APPEARANCE_VERSION)
    assert.equal(published.impactModel, IMPACT_MODEL_VERSION)
    assert.equal(published.recentImpactModel, RECENT_IMPACT_MODEL_VERSION)
    cache.dispose(); queries.clear()
    const reopened = client(), reopenedCache = setupPublicQueryCache(reopened, { storage: saved })
    assert.deepEqual(reopened.getQueryData(key), { matches: 20, runs: 252 })
    reopenedCache.dispose(); reopened.clear()
  }
})

test('live scores, ICC responses, status, and search terms are never persisted as historical data', () => {
  setCatalogRevision('a')
  const saved = storage(), first = client(), watcher = setupPublicQueryCache(first, { storage: saved })
  const excluded = [['live', 'matches'], ['rankings', 'icc', 'ODI'], ['catalog', 'status'], ['search', 'suggestions', 'private term'], ['players', 'list', { search: 'private term' }]]
  for (const key of excluded) first.setQueryData(key, { value: true })
  first.setQueryData(['matches', 'list', { format: 'ODI' }], { matches: [] })
  watcher.flush(); watcher.dispose(); first.clear()
  const next = client(), nextCache = setupPublicQueryCache(next, { storage: saved })
  for (const key of excluded) assert.equal(next.getQueryData(key), undefined)
  assert.deepEqual(next.getQueryData(['matches', 'list', { format: 'ODI' }]), { matches: [] })
  nextCache.dispose(); next.clear()
})

test('a changed catalog revision, expired data and invalidated queries cannot reappear as current cache entries', () => {
  const saved = storage(), first = client(); setCatalogRevision('old')
  const watcher = setupPublicQueryCache(first, { storage: saved })
  const key = ['teams', 'detail', 'india', 'Test']
  first.setQueryData(key, { wins: 5 })
  watcher.flush()
  setCatalogRevision('new')
  watcher.flush()
  const next = client(), nextCache = setupPublicQueryCache(next, { storage: saved })
  assert.equal(next.getQueryData(key), undefined)
  first.setQueryData(key, { wins: 6 }, { updatedAt: Date.now() - 7 * 3600000 })
  watcher.flush()
  const expired = client(), expiredCache = setupPublicQueryCache(expired, { storage: saved })
  assert.equal(expired.getQueryData(key), undefined)
  for (const pair of [[watcher, first], [nextCache, next], [expiredCache, expired]]) { pair[0].dispose(); pair[1].clear() }
})

test('storage failures leave ordinary network fetching and cached query data usable', async () => {
  const broken = { getItem() { throw new Error('disabled') }, setItem() { throw new Error('quota') }, removeItem() { throw new Error('disabled') } }
  const queries = client(), watcher = setupPublicQueryCache(queries, { storage: broken })
  const result = await queries.fetchQuery({ queryKey: ['venues', 'list'], queryFn: async () => ({ venues: [1] }) })
  assert.deepEqual(result, { venues: [1] })
  assert.doesNotThrow(watcher.flush)
  watcher.dispose(); queries.clear()
})
