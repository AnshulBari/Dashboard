import assert from 'node:assert/strict'
import test from 'node:test'
import { feedLoadedLabel, shouldRefreshFeed } from '../src/lib/liveFeedStatus.ts'

test('a hidden or offscreen feed does not trigger the host refresh job, even when overdue', () => {
  assert.equal(shouldRefreshFeed(true, false, 100, 1_000_000, 65_000), false)
  assert.equal(shouldRefreshFeed(false, true, 100, 1_000_000, 65_000), false)
  assert.equal(shouldRefreshFeed(false, false, 100, 1_000_000, 65_000), false)
})

test('the visible feed refreshes at 65 seconds and is immediately due after returning from a hidden tab', () => {
  assert.equal(shouldRefreshFeed(true, true, 100, 65_099, 65_000), false)
  assert.equal(shouldRefreshFeed(true, true, 100, 65_100, 65_000), true)
  assert.equal(shouldRefreshFeed(true, true, 100, 1_000_000, 65_000), true)
})

test('the age describes iframe load time rather than claiming a score update', () => {
  assert.equal(feedLoadedLabel(null, 1_000_000), 'Waiting for the live feed')
  assert.equal(feedLoadedLabel(1_000, 2_000), 'Feed loaded just now')
  assert.equal(feedLoadedLabel(1_000, 66_000), 'Feed loaded 1m ago')
  assert.equal(feedLoadedLabel(1_000, 36_000), 'Feed loaded 35s ago')
  assert.equal(feedLoadedLabel(1_000, 3_601_000), 'Feed loaded 1h ago')
  assert.equal(feedLoadedLabel(2_000, 1_000), 'Feed loaded just now')
})
