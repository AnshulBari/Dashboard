import assert from 'node:assert/strict'
import test from 'node:test'
import { groupCareerSources } from '../src/lib/careerCoverage.ts'

test('a shared career page is credited once while retaining every format and its oldest check', () => {
  const groups = groupCareerSources([
    { format: 'Test', name: 'Cricbuzz', url: 'https://www.cricbuzz.com/profiles/25', checked_at: '2026-12-23T12:00:00Z' },
    { format: 'ODI', name: 'Cricbuzz', url: 'https://www.cricbuzz.com/profiles/25', checked_at: '2026-12-22T12:00:00Z' },
    { format: 'T20', name: 'Cricbuzz', url: 'https://www.cricbuzz.com/profiles/25', checked_at: '2026-12-23T12:00:00Z' },
  ])
  assert.deepEqual(groups, [{ name: 'Cricbuzz', url: 'https://www.cricbuzz.com/profiles/25', formats: ['Test', 'ODI', 'IPL'], checkedAt: '2026-12-22T12:00:00Z' }])
})

test('different career sources remain independently attributed', () => {
  const groups = groupCareerSources([
    { format: 'Test', name: 'ICC', url: 'https://www.icc-cricket.com/players/2962', checked_at: '2026-12-23T12:00:00Z' },
    { format: 'T20', name: 'Cricbuzz', url: 'https://www.cricbuzz.com/profiles/25', checked_at: '2026-12-22T12:00:00Z' },
  ])
  assert.equal(groups.length, 2)
  assert.deepEqual(groups.map(group => group.formats), [['Test'], ['IPL']])
})

test('missing or invalid check dates cannot imply the whole source group was recently verified', () => {
  const groups = groupCareerSources([
    { format: 'Test', name: 'ICC', url: 'https://www.icc-cricket.com/players/2962', checked_at: '2026-12-23T12:00:00Z' },
    { format: 'ODI', name: 'ICC', url: 'https://www.icc-cricket.com/players/2962', checked_at: null },
    { format: 'ODI', name: 'ICC', url: 'https://www.icc-cricket.com/players/2962', checked_at: 'invalid' },
  ])
  assert.equal(groups[0].checkedAt, null)
  assert.deepEqual(groups[0].formats, ['Test', 'ODI'])
  assert.deepEqual(groupCareerSources(), [])
})
