import assert from 'node:assert/strict'
import test from 'node:test'
import { dedupeVenueCards, hasTeamStatistics } from '../src/lib/catalogPresentation.ts'

test('known Mirpur and Queens Sports Club labels show one unchanged source record per ground', () => {
  const rows = [
    { id: 'mirpur-small', name: 'Sher-e-Bangla National Cricket Stadium', country: 'Bangladesh', total_matches: 4 },
    { id: 'mirpur', name: 'Shere Bangla National Stadium, Mirpur', city: 'Mirpur', country: 'Bangladesh', total_matches: 31 },
    { id: 'queens', name: 'Queens Sports Club, Bulawayo', country: 'Zimbabwe', total_matches: 20 },
    { id: 'queens-small', name: "Queen’s Sports Club", city: 'Bulawayo', total_matches: 7 },
  ]
  const result = dedupeVenueCards(rows)
  assert.deepEqual(result.map(row => row.id), ['mirpur', 'queens'])
  assert.equal(result[0], rows[1])
  assert.equal(result[0].total_matches, 31, 'overlapping catalog records must never be summed')
  assert.equal(rows.length, 4)
})

test('similar names in different locations and distinct grounds remain separate', () => {
  const rows = [
    { id: 'a', name: 'National Cricket Stadium', city: 'Dhaka', country: 'Bangladesh' },
    { id: 'b', name: 'National Cricket Stadium', city: 'Karachi', country: 'Pakistan' },
    { id: 'c', name: 'Queens Sports Club', city: 'London', country: 'England' },
    { id: 'd', name: 'Queens Sports Club', city: 'Bulawayo', country: 'Zimbabwe' },
  ]
  assert.equal(dedupeVenueCards(rows).length, 4)
})

test('empty and non-finite team totals cannot produce misleading win percentage cards', () => {
  for (const matches of [0, null, undefined, -1, NaN, Infinity]) assert.equal(hasTeamStatistics({ matches }), false)
  assert.equal(hasTeamStatistics({ matches: 1 }), true)
  assert.equal(hasTeamStatistics({ matches: 123 }), true)
})
