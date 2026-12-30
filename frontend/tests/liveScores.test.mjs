import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { CRICKET_PULSE_ORIGIN, CRICKET_PULSE_SANDBOX, liveEmbedHeight } from '../src/lib/liveScores.ts'

test('the external score frame can render scripts and chosen links without controlling the host page', () => {
  const permissions = new Set(CRICKET_PULSE_SANDBOX.split(' '))
  assert.equal(permissions.has('allow-scripts'), true)
  assert.equal(permissions.has('allow-same-origin'), true)
  assert.equal(permissions.has('allow-popups'), true)
  for (const permission of ['allow-top-navigation', 'allow-top-navigation-by-user-activation', 'allow-forms', 'allow-downloads', 'allow-modals']) {
    assert.equal(permissions.has(permission), false)
  }
  const html = renderToStaticMarkup(createElement('iframe', { src: `${CRICKET_PULSE_ORIGIN}/embed/live`, sandbox: CRICKET_PULSE_SANDBOX }))
  assert.match(html, /\ssandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"/)
})

test('only the active provider frame may supply a finite bounded resize message', () => {
  const frame = {}, otherFrame = {}
  const message = { origin: CRICKET_PULSE_ORIGIN, source: frame, data: { type: 'cpl-embed-height', height: 360.2 } }
  assert.equal(liveEmbedHeight(message, frame), 361)
  assert.equal(liveEmbedHeight({ ...message, origin: 'https://attacker.test' }, frame), null)
  assert.equal(liveEmbedHeight({ ...message, origin: `${CRICKET_PULSE_ORIGIN}.attacker.test` }, frame), null)
  assert.equal(liveEmbedHeight({ ...message, source: otherFrame }, frame), null)
  assert.equal(liveEmbedHeight(message, null), null)
  for (const height of [0, 99, 4001, Infinity, NaN, '360', null]) {
    assert.equal(liveEmbedHeight({ ...message, data: { type: 'cpl-embed-height', height } }, frame), null)
  }
  for (const data of [null, {}, 'cpl-embed-height', { type: 'redirect', height: 360, url: 'https://attacker.test/' }]) {
    assert.equal(liveEmbedHeight({ ...message, data }, frame), null)
  }
})
