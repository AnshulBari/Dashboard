import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { externalLinkProps, internalCatalogHref, safeExternalUrl } from '../src/lib/safeUrls.ts'

const player = '/players/4ede8ada-aca1-4e94-9133-6539d12baaa5'
const competition = '/competitions/23940cab-3bca-4ed1-88d6-41f026815692'

test('published source links accept ordinary web URLs and retain opener isolation', () => {
  for (const url of ['https://www.icc-cricket.com/players/67777', 'http://example.test/source?q=one&format=ODI']) {
    assert.equal(safeExternalUrl(url), url)
    const html = renderToStaticMarkup(createElement('a', externalLinkProps(url), 'Published source'))
    assert.match(html, /href="https?:\/\//)
    assert.match(html, /target="_blank"/)
    assert.match(html, /rel="noopener noreferrer"/)
  }
})

test('untrusted source metadata never renders executable, credential-bearing or malformed link targets', () => {
  for (const url of [
    'javascript:alert(document.domain)', 'JaVaScRiPt:alert(1)', '  javascript:alert(1)',
    'java\nscript:alert(1)', '\u0000javascript:alert(1)', 'data:text/html,<script>alert(1)</script>',
    'vbscript:msgbox(1)', 'file:///etc/passwd', 'blob:https://example.test/one',
    '//attacker.test/source', '/source', 'https://trusted.test@attacker.test/',
    'https://user:password@example.test/', 'https:\\attacker.test/',
    'https://example.test/\r\nheader', '', null, undefined, {}, 12,
  ]) {
    assert.equal(safeExternalUrl(url), undefined)
    const html = renderToStaticMarkup(createElement('a', externalLinkProps(url), 'Published source'))
    assert.doesNotMatch(html, /\shref=/)
    assert.equal(html.includes('javascript:'), false)
    assert.match(html, />Published source<\/a>$/)
  }
})

test('search navigation preserves catalog profiles and supported query state', () => {
  for (const url of [player, `${player}?format=T20I`, `${competition}?season=907bc8c0-9311-46e9-8664-be7def47098d`, `${player}/#statistics`]) {
    assert.equal(internalCatalogHref(url), url)
  }
})

test('search suggestions cannot leave the catalog through schemes, authority syntax or normalized paths', () => {
  for (const url of [
    'javascript:alert(1)', 'data:text/html,<script>alert(1)</script>', 'https://attacker.test/',
    `https://crease.invalid${player}`, `//attacker.test${player}`, `\\attacker.test${player}`,
    `/\\attacker.test${player}`, `/players/../${competition.slice(1)}`, `/players/%2e%2e${competition}`,
    `${player}\n`, `/players/${encodeURIComponent('https://attacker.test')}`, '/api/private', '/players/',
    'players/4ede8ada-aca1-4e94-9133-6539d12baaa5', '', null, undefined, {}, 12,
  ]) assert.equal(internalCatalogHref(url), null)
})
