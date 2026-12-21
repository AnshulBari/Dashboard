import assert from 'node:assert/strict'
import test from 'node:test'
import { normalizeFormat, pageFormat, hasFormatFilter, formatParams } from '../src/lib/formats.ts'

test('old and lowercase links resolve to the same API format', () => {
  for (const input of ['ODI', 'odi', 'Odi']) assert.equal(normalizeFormat(input), 'ODI')
  assert.equal(normalizeFormat('TEST'), 'Test')
  assert.equal(normalizeFormat('ipl'), 'T20')
  assert.equal(normalizeFormat(null), 'International')
})
test('rankings always have one supported official format', () => {
  assert.equal(pageFormat('/rankings', null), 'Test')
  assert.equal(pageFormat('/rankings', 'intl'), 'Test')
  assert.equal(pageFormat('/rankings', 't20'), 'T20I')
  assert.equal(pageFormat('/rankings', 'odi'), 'ODI')
})
test('unfilterable pages cannot inherit a misleading active format', () => {
  for (const page of ['/live', '/coverage', '/methodology', '/matches/id', '/competitions/id']) {
    assert.equal(hasFormatFilter(page), false)
    assert.equal(pageFormat(page, 'odi'), 'International')
  }
  for (const page of ['/', '/matches', '/matchups', '/players/id', '/teams', '/venues/id']) assert.equal(hasFormatFilter(page), true)
})
test('changing a format preserves search and edition controls and yields a canonical share URL', () => {
  const original = new URLSearchParams('search=Kohli&season=2023&format=TEST')
  const next = formatParams(original, 'ODI')
  assert.equal(next.get('search'), 'Kohli')
  assert.equal(next.get('season'), '2023')
  assert.deepEqual(next.getAll('format'), ['odi'])
  assert.equal(original.get('format'), 'TEST')
  assert.equal(formatParams(next, 'International').has('format'), false)
})
