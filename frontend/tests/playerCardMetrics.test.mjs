import assert from 'node:assert/strict'
import test from 'node:test'
import { displayPlayerMetric, playerCardMetrics, playerLeaderboardHref, playerProfileHref, playerSortOrder, validPlayerSort } from '../src/lib/playerCardMetrics.ts'

const player = {role:'bowler',career_runs:275,batting_innings:25,batting_average:13.1,strike_rate:50.5,
  career_wickets:58,bowling_innings:26,bowling_average:22.4,bowling_strike_rate:42.7,economy:3.15}

test('wickets and bowling rate leaderboards display bowling values instead of tail-end batting', () => {
  for (const sortBy of ['career_wickets','bowling_average','bowling_strike_rate']) {
    const metrics=playerCardMetrics(player,sortBy,'recent')
    assert.deepEqual(metrics.map(metric=>metric.key),['bowling_average','bowling_strike_rate','career_wickets'])
    assert.deepEqual(metrics.map(metric=>metric.value),[22.4,42.7,58])
    assert.equal(metrics[2].label,'18m wickets')
  }
  const economy=playerCardMetrics(player,'economy','recent')
  assert.equal(economy[1].key,'economy')
  assert.equal(displayPlayerMetric(economy[1]),'3.15')
})

test('explicit batting boards retain batting metrics even for a specialist bowler', () => {
  for (const sortBy of ['career_runs','batting_average','strike_rate']) {
    assert.deepEqual(playerCardMetrics(player,sortBy,'recent').map(metric=>metric.value),[13.1,50.5,275])
  }
})

test('impact cards select published bowling roles while allowing a batting allrounder to lead with batting', () => {
  assert.equal(playerCardMetrics(player,'impact_score','recent')[0].key,'bowling_average')
  assert.equal(playerCardMetrics({...player,role:'allrounder',role_detail:'bowling_allrounder'},'impact_score','career')[0].key,'bowling_average')
  assert.equal(playerCardMetrics({...player,role:'allrounder',role_detail:'batting_allrounder'},'impact_score','career')[0].key,'batting_average')
  assert.equal(playerCardMetrics({...player,primary_skill:'batting'},'impact_score','career')[0].key,'batting_average')
})

test('lower bowling rates rank first and higher batting rates and totals rank first', () => {
  for (const sortBy of ['bowling_average','bowling_strike_rate','economy']) assert.equal(playerSortOrder(sortBy),'asc')
  for (const sortBy of ['impact_score','career_runs','career_wickets','batting_average','strike_rate']) assert.equal(playerSortOrder(sortBy),'desc')
})

test('card scopes follow the actual response and missing metrics remain unknown', () => {
  assert.equal(playerCardMetrics(player,'career_wickets','season')[2].label,'Season wickets')
  assert.equal(playerCardMetrics(player,'career_runs','career')[2].label,'Career runs')
  const missing=playerCardMetrics({career_wickets:0},'bowling_average','recent')
  assert.equal(displayPlayerMetric(missing[0]),'—')
  assert.equal(displayPlayerMetric(missing[2]),'0')
})

test('IPL season links open the default international career while specific internationals keep their format', () => {
  assert.equal(playerProfileHref('player-1','T20'),'/players/player-1')
  assert.equal(playerProfileHref('player-1','International'),'/players/player-1')
  assert.equal(playerProfileHref('player-1','Test'),'/players/player-1?format=Test')
  assert.equal(playerProfileHref('player-1','ODI'),'/players/player-1?format=ODI')
})

test('see all keeps the selected ranking without exposing arbitrary sort keys', () => {
  assert.equal(playerLeaderboardHref('Test','career_wickets'),'/players?format=Test&sort=career_wickets')
  assert.equal(playerLeaderboardHref('International','impact_score'),'/players')
  assert.equal(validPlayerSort('bowling_average'),'bowling_average')
  assert.equal(validPlayerSort('unexpected'),'impact_score')
})
