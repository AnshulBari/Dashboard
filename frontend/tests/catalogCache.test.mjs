import assert from 'node:assert/strict'
import test from 'node:test'
import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { CAREER_SCOPE_VERSION, createCatalogBootstrap, getCatalogRevision, IMPACT_MODEL_VERSION, isHistoricalEndpoint, isHistoricalQuery, RECENT_APPEARANCE_VERSION, refreshHistoricalCatalog, setCatalogRevision, withCatalogVersion } from '../src/lib/catalogCache.ts'

test('new catalog revisions preserve historical filters and give each import a new cache URL', () => {
  const first = new URL(withCatalogVersion('/matches/?format=ODI&recent_only=true&limit=6', '2026-12-16T08:00:00Z'), 'https://crease.test')
  const next = new URL(withCatalogVersion('/matches/?format=ODI&recent_only=true&limit=6', '2026-12-16T08:15:00Z'), 'https://crease.test')
  assert.equal(first.searchParams.get('format'), 'ODI')
  assert.equal(first.searchParams.get('recent_only'), 'true')
  assert.equal(first.searchParams.get('limit'), '6')
  assert.equal(next.searchParams.get('catalog_version'), '2026-12-16T08:15:00Z')
  assert.notEqual(first.href, next.href)
})

test('eligibility presentation has an independent cache version while v4 mathematics stays fixed', () => {
  const url = new URL(withCatalogVersion('/players/player-1?format=Test', null), 'https://crease.test')
  assert.equal(url.searchParams.get('impact_model'), IMPACT_MODEL_VERSION)
  assert.equal(url.searchParams.get('impact_presentation'), 'published-primary-v1')
  assert.equal(url.searchParams.get('recent_impact_model'), 'recent-impact-v3')
})

test('expanded Full Member opponent scope gets fresh historical URLs even without a catalog revision', () => {
  assert.equal(CAREER_SCOPE_VERSION, 'full-member-opponents-v2')
  for (const endpoint of ['/players/player-1?format=T20I', '/matches/fixture-1', '/analytics/players/p1/career', '/teams/india', '/catalog/coverage', '/catalog/recent-coverage']) {
    const url = new URL(withCatalogVersion(endpoint, null), 'https://crease.test')
    assert.equal(url.searchParams.get('career_scope'), CAREER_SCOPE_VERSION)
    assert.equal(url.searchParams.get('catalog_version'), null)
  }
  const old = '/players/p1?format=T20I&career_scope=old'
  const next = new URL(withCatalogVersion(old, null), 'https://crease.test')
  assert.deepEqual(next.searchParams.getAll('career_scope'), [CAREER_SCOPE_VERSION])
  assert.equal(next.searchParams.get('impact_model'), IMPACT_MODEL_VERSION)
})

test('live scores, ICC rankings, and status checks keep their independent cache behavior', () => {
  for (const endpoint of ['/catalog/status', '/live/', '/live/123', '/rankings/icc?format=ODI', '/api/rankings/icc/', '/rankings/?source=icc&format=Test']) {
    assert.equal(withCatalogVersion(endpoint, 'new-revision'), endpoint)
    assert.equal(withCatalogVersion(endpoint, null), endpoint)
    assert.equal(isHistoricalEndpoint(endpoint), false)
  }
  assert.equal(isHistoricalQuery(['live', 'matches']), false)
  assert.equal(isHistoricalQuery(['catalog', 'status']), false)
  assert.equal(isHistoricalQuery(['rankings', 'icc', 'ODI', 'batting']), false)
})

test('historical detail, list, and platform ranking queries are invalidated together', () => {
  for (const key of [
    ['players', 'detail', 'kohli', 'Test'],
    ['teams', 'analytics', 'india', 'ODI'],
    ['venues', 'list', { recent_only: true }],
    ['competitions', 'dashboard', 'cwc', '2023'],
    ['matches', 'scorecard', '123'],
    ['analytics', 'dataCompleteness'],
    ['catalog', 'coverage'],
    ['catalog', 'recent-coverage'],
    ['rankings', 'platform', 'T20I', 'batting'],
    ['search', 'suggestions', 'Kohli', 'International'],
  ]) assert.equal(isHistoricalQuery(key), true)
  assert.equal(isHistoricalQuery([]), false)
  assert.equal(isHistoricalQuery(['unrelated', 'feature']), false)
})

test('an existing version is replaced rather than duplicated', () => {
  const result = new URL(withCatalogVersion('/players/p1?format=Test&catalog_version=old', 'new'), 'https://crease.test')
  assert.deepEqual(result.searchParams.getAll('catalog_version'), ['new'])
  assert.equal(result.searchParams.get('format'), 'Test')
})

test('name presentation gets fresh historical cache entries even before the first revision check', () => {
  for (const endpoint of ['/venues/?recent_only=true', '/matches/one', '/matchups/', '/search/suggestions?q=Sachin', '/teams/india']) {
    const next = new URL(withCatalogVersion(endpoint, null), 'https://crease.test')
    assert.equal(next.searchParams.get('player_identity'), 'registry-splits-v3')
    assert.equal(next.searchParams.get('catalog_version'), null)
  }
})

test('methodology deployments give every impact consumer a new CDN cache key, even without an import revision', () => {
  for (const endpoint of [
    '/players/?format=International&recent_only=false',
    '/api/players/p1?format=Test', '/players/p1/impact?format=ODI',
    '/analytics/players/p1/career', '/dashboard/summary?format=ODI',
    '/rankings/platform?format=Test', '/rankings/?source=platform&format=ODI',
  ]) {
    for (const revision of [null, 'same-source-revision']) {
      const result = new URL(withCatalogVersion(endpoint, revision), 'https://crease.test')
      assert.equal(result.searchParams.get('impact_model'), IMPACT_MODEL_VERSION)
      assert.equal(result.searchParams.get('catalog_version'), revision)
      const original = new URL(endpoint, 'https://crease.test')
      for (const [key, value] of original.searchParams) assert.equal(result.searchParams.get(key), value)
    }
  }
  const replaced = new URL(withCatalogVersion('/players/p1?impact_model=old&impact_model=older', null), 'https://crease.test')
  assert.deepEqual(replaced.searchParams.getAll('impact_model'), [IMPACT_MODEL_VERSION])
  assert.equal(withCatalogVersion('https://another.test/players/p1', null), 'https://another.test/players/p1')
})

test('methodology changes do not split independent match, team, venue, competition or source-metadata caches', () => {
  for (const endpoint of ['/matches/1', '/teams/india', '/venues/1', '/competitions/cwc', '/catalog/coverage']) {
    const result = new URL(withCatalogVersion(endpoint, 'source'), 'https://crease.test')
    assert.equal(result.searchParams.get('catalog_version'), 'source')
    assert.equal(result.searchParams.has('impact_model'), false)
  }
})

test('played lineup appearance fixes refresh player consumers without changing impact methodology', () => {
  assert.equal(RECENT_APPEARANCE_VERSION, 'source-lineups-v1')
  for (const endpoint of [
    '/players/?format=T20I&recent_only=true', '/players/?format=International&recent_only=false',
    '/api/players/p1?format=ODI', '/players/p1/batting?format=ODI', '/players/p1/impact',
    '/analytics/players/p1/career', '/dashboard/summary?format=T20I',
    '/rankings/platform?format=Test', '/rankings/?source=platform&format=ODI',
  ]) {
    for (const revision of [null, 'same-source-revision']) {
      const result = new URL(withCatalogVersion(endpoint, revision), 'https://crease.test')
      assert.equal(result.searchParams.get('recent_appearances'), RECENT_APPEARANCE_VERSION)
      assert.equal(result.searchParams.get('catalog_version'), revision)
      assert.equal(result.searchParams.get('impact_model'), IMPACT_MODEL_VERSION)
      assert.equal(result.searchParams.get('impact_presentation'), 'published-primary-v1')
      assert.equal(result.searchParams.get('recent_impact_model'), 'recent-impact-v3')
      const original = new URL(endpoint, 'https://crease.test')
      for (const [key, value] of original.searchParams) assert.equal(result.searchParams.get(key), value)
    }
  }
  const replaced = new URL(withCatalogVersion('/players/?recent_appearances=old&recent_appearances=older', null), 'https://crease.test')
  assert.deepEqual(replaced.searchParams.getAll('recent_appearances'), [RECENT_APPEARANCE_VERSION])
})

test('played lineup appearance fixes keep unrelated endpoint cache keys unchanged', () => {
  for (const endpoint of [
    '/matches/1', '/teams/india', '/venues/1', '/competitions/cwc', '/matchups/',
    '/catalog/coverage', '/catalog/recent-coverage', '/catalog/status', '/search/suggestions?q=Usman',
    '/analytics/matches/1/detail', '/analytics/teams/india/history',
    '/analytics/venues/1/players', '/analytics/data-completeness',
    '/live/', '/rankings/icc?format=ODI', '/rankings/?source=icc&format=Test',
  ]) {
    const result = new URL(withCatalogVersion(endpoint, 'same-source'), 'https://crease.test')
    assert.equal(result.searchParams.has('recent_appearances'), false)
  }
})

test('revision updates work even when browser storage is unavailable', () => {
  const existingStorage = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  Object.defineProperty(globalThis, 'sessionStorage', {
    configurable: true,
    get() { throw new Error('Storage disabled') },
  })
  try {
    setCatalogRevision('latest-published-import')
    assert.equal(getCatalogRevision(), 'latest-published-import')
    assert.equal(new URL(withCatalogVersion('/teams/?format=ODI'), 'https://crease.test').searchParams.get('catalog_version'), 'latest-published-import')
  } finally {
    if (existingStorage) Object.defineProperty(globalThis, 'sessionStorage', existingStorage)
    else delete globalThis.sessionStorage
  }
})

test('an initial old-cache response cannot overwrite a newer imported revision', async () => {
  setCatalogRevision('old-catalog')
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const requests = []
  const preservedCounts = { live: 0, icc: 0, status: 0 }
  const subscriptions = []
  const historical = new QueryObserver(queryClient, {
    queryKey: ['players', 'list'],
    queryFn: () => new Promise(resolve => requests.push({ version: getCatalogRevision(), resolve })),
  })
  subscriptions.push(historical.subscribe(() => {}))
  for (const [name, queryKey] of [
    ['live', ['live', 'matches']],
    ['icc', ['rankings', 'icc', 'ODI', 'batting']],
    ['status', ['catalog', 'status']],
  ]) {
    const observer = new QueryObserver(queryClient, {
      queryKey,
      queryFn: async () => { preservedCounts[name] += 1; return { name } },
    })
    subscriptions.push(observer.subscribe(() => {}))
  }
  try {
    assert.equal(requests.length, 1)
    const refresh = refreshHistoricalCatalog(queryClient, 'new-catalog')
    for (let attempt = 0; attempt < 20 && requests.length < 2; attempt += 1) {
      await new Promise(resolve => setImmediate(resolve))
    }
    assert.equal(requests.length, 2)
    assert.deepEqual(requests.map(request => request.version), ['old-catalog', 'new-catalog'])
    requests[1].resolve({ revision: 'new-catalog' })
    await refresh
    requests[0].resolve({ revision: 'old-catalog' })
    await new Promise(resolve => setImmediate(resolve))
    assert.deepEqual(queryClient.getQueryData(['players', 'list']), { revision: 'new-catalog' })
    assert.deepEqual(preservedCounts, { live: 1, icc: 1, status: 1 })
  } finally {
    subscriptions.forEach(unsubscribe => unsubscribe())
    queryClient.clear()
  }
})

test('first-visit historical requests share one status check and start with its revision', async () => {
  let current = null, requests = 0, finish
  const bootstrap = createCatalogBootstrap(() => { requests++; return new Promise(resolve => { finish = resolve }) }, {
    getRevision: () => current, setRevision: value => { current = value }, timeoutMs: 1000,
  })
  const status = bootstrap.status()
  const gates = Array.from({ length: 4 }, () => bootstrap.ready())
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(requests, 1)
  finish({ catalog_revision: 'current' })
  await Promise.all([...gates, status])
  assert.equal(current, 'current')
  await bootstrap.ready()
  assert.equal(requests, 1)
})

test('a slow status check fails open, leaving late revision adoption to normal invalidation', async () => {
  let current = null, finish, requests = 0
  const bootstrap = createCatalogBootstrap(() => { requests++; return new Promise(resolve => { finish = resolve }) }, {
    getRevision: () => current, setRevision: value => { current = value }, timeoutMs: 1,
  })
  await bootstrap.ready()
  assert.equal(current, null)
  const status = bootstrap.status()
  assert.equal(requests, 1)
  finish({ catalog_revision: 'late' })
  assert.deepEqual(await status, { catalog_revision: 'late' })
  assert.equal(current, null)
})

test('known versions never wait, failures never block pages, and live/ICC remain independent', async () => {
  let called = 0
  const known = createCatalogBootstrap(() => { called++; return new Promise(() => {}) }, { getRevision: () => 'saved' })
  await known.ready()
  assert.equal(called, 0)
  const failed = createCatalogBootstrap(async () => { throw new Error('offline') }, { getRevision: () => null })
  await failed.ready()
  assert.equal(isHistoricalEndpoint('/api/players/p1?format=ODI'), true)
  for (const path of ['/catalog/status', '/live/', '/rankings/icc?format=Test']) assert.equal(isHistoricalEndpoint(path), false)
})
