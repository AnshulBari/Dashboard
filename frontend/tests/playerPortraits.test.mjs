import assert from 'node:assert/strict'
import test from 'node:test'
import { DEFAULT_PLAYER_PORTRAIT, playerInitials, portraitImageProps } from '../src/lib/playerPortraits.ts'

const source = '/assets/players/optimized/v1/espn-303669-aabbccddeeff-80.webp'

test('scorecards request 24 or 48 pixel images rather than full headshots', () => {
  const props = portraitImageProps(source, 'xs')
  assert.equal(props.src, source.replace('-80.webp', '-24.webp'))
  assert.equal(props.sizes, '24px')
  assert.match(props.srcSet, /-24\.webp 24w, .*?-48\.webp 48w$/)
  assert.equal(props.width, 24)
  assert.equal(props.height, 24)
})

test('leaderboards and cards request exactly their 40px or 48px display sizes and 2x variants', () => {
  for (const [size, width] of [['sm', 40], ['md', 48]]) {
    const props = portraitImageProps(source, size)
    assert.equal(props.sizes, `${width}px`)
    assert.equal(props.width, width)
    assert.equal(props.height, width)
    const candidates = props.srcSet.split(', ')
    assert.deepEqual(candidates.map(candidate => Number(candidate.split(' ')[1].slice(0, -1))), [width, width * 2])
  }
})

test('profile photos adapt at the same mobile breakpoint as the layout', () => {
  const props = portraitImageProps(source, 'hero')
  assert.equal(props.sizes, '(min-width: 640px) 112px, 80px')
  assert.deepEqual(props.srcSet.split(', ').map(value => Number(value.split(' ')[1].slice(0, -1))), [80, 112, 160, 224])
})

test('the spotlight reserves its 104px phone crop and requests existing 112px or 208px derivatives', () => {
  const props = portraitImageProps(source, 'spotlight')
  assert.equal(props.sizes, '(max-width: 767px) 104px, (max-width: 1023px) and (orientation: landscape) and (max-height: 500px) 104px, 208px')
  assert.deepEqual(props.srcSet.split(', ').map(value => Number(value.split(' ')[1].slice(0, -1))), [112, 208, 416])
})

test('missing player photos use readable initials, including Unicode names and unknown records', () => {
  assert.equal(playerInitials('  Virat   Kohli  '), 'VK')
  assert.equal(playerInitials('Shakib'), 'SH')
  assert.equal(playerInitials('Émile Durand'), 'ÉD')
  assert.equal(playerInitials(null), '?')
  assert.equal(playerInitials('Unknown player'), '?')
})

test('the shared vector fallback does not create per-player image transformations', () => {
  const props = portraitImageProps(DEFAULT_PLAYER_PORTRAIT, 'hero')
  assert.equal(props.src, DEFAULT_PLAYER_PORTRAIT)
  assert.equal(props.srcSet, undefined)
  assert.equal(props.sizes, undefined)
})

test('unknown image URLs are not rewritten into nonexistent local variants', () => {
  const original = 'https://example.test/photo.webp'
  assert.equal(portraitImageProps(original, 'sm').src, original)
  assert.equal(portraitImageProps(original, 'sm').srcSet, undefined)
})
