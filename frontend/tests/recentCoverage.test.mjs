import assert from 'node:assert/strict'
import test from 'node:test'
import { recentCoverageText } from '../src/lib/recentCoverage.ts'

const base = {
  status: 'complete_for_source', source_indexed_matches: 17,
  complete_scorecard_matches: 16, no_play_matches: 1,
  caveat: 'The source index may lag played matches.',
}

test('source-complete coverage identifies its actual denominator and no-play fixtures', () => {
  const result = recentCoverageText(base)
  assert.equal(result.summary, 'Based on 17 indexed matches: 16 complete scorecards, 1 without play.')
  assert.equal(result.warning, null)
  assert.equal(result.caveat, base.caveat)
  assert.doesNotMatch(result.summary, /100%|all official|complete 18.month/i)
})

test('partial coverage preserves the backend deficit warning', () => {
  const result = recentCoverageText({ ...base, status: 'partial', message: 'Coverage incomplete: 3 missing matches.' })
  assert.equal(result.warning, 'Coverage incomplete: 3 missing matches.')
  assert.match(result.summary, /17 indexed matches/)
})

test('absent or unavailable metadata cannot silently imply verified coverage', () => {
  for (const coverage of [undefined, null, { ...base, status: 'unavailable', message: 'Coverage unavailable: no indexed fixtures.' }]) {
    const result = recentCoverageText(coverage)
    assert.match(result.summary, /has not been verified/)
    assert.match(result.warning, /Coverage unavailable/)
  }
})

test('a one-match source index uses singular labels without inventing no-play cards', () => {
  const result = recentCoverageText({ ...base, source_indexed_matches: 1, complete_scorecard_matches: 1, no_play_matches: 0 })
  assert.equal(result.summary, 'Based on 1 indexed match: 1 complete scorecard.')
})
