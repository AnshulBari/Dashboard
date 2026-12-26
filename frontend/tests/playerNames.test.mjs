import assert from 'node:assert/strict'
import test from 'node:test'
import { canonicalPlayerLocation, playerDisplayName } from '../src/lib/playerNames.ts'

const oldId = '11111111-2222-4333-8444-555555555555'
const canonicalId = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'

test('published professional names take precedence over source initials without inventing expansions', () => {
  assert.equal(playerDisplayName({name:'G Gambhir',full_name:'Gautam Gambhir'}),'Gautam Gambhir')
  assert.equal(playerDisplayName({name:'SR Tendulkar',full_name:'Sachin Tendulkar'}),'Sachin Tendulkar')
  assert.equal(playerDisplayName({name:'SR Tendulkar',full_name:'Sachin Ramesh Tendulkar',display_name:'Sachin Tendulkar'}),'Sachin Tendulkar')
  assert.equal(playerDisplayName({name:'A Khan'}),'A Khan')
})

test('empty published labels fall back to supplied names while accents and punctuation remain intact', () => {
  assert.equal(playerDisplayName({display_name:' ',full_name:null,name:'  Quinton de Kock  '}),'Quinton de Kock')
  assert.equal(playerDisplayName({name:'P de Silva',full_name:'Pé de Silva-Singh'}),'Pé de Silva-Singh')
  assert.equal(playerDisplayName({canonical_name:'Unverified Initials'}),'Unverified Initials')
  assert.equal(playerDisplayName(undefined),'Unknown player')
})

test('an alias bookmark resolves to the exact canonical UUID while preserving format and fragment', () => {
  assert.deepEqual(canonicalPlayerLocation(oldId,canonicalId,'?format=Test&from=search','#bowling'),{
    pathname:`/players/${canonicalId}`,search:'?format=Test&from=search',hash:'#bowling',
  })
  assert.deepEqual(canonicalPlayerLocation(oldId,canonicalId,'?format=T20'),{
    pathname:`/players/${canonicalId}`,search:'?format=T20',hash:'',
  })
})

test('canonical routes are stable and uppercase UUIDs normalize once', () => {
  assert.equal(canonicalPlayerLocation(canonicalId,canonicalId,'?format=ODI'),null)
  const first=canonicalPlayerLocation(canonicalId.toUpperCase(),canonicalId.toUpperCase())
  assert.equal(first.pathname,`/players/${canonicalId}`)
  assert.equal(canonicalPlayerLocation(canonicalId,canonicalId.toUpperCase()),null)
})

test('missing or malformed canonical identities never create guessed or external redirects', () => {
  for(const id of [undefined,null,'','3993','SR Tendulkar','https://example.com','../teams/india',`${canonicalId}?format=ODI`]) {
    assert.equal(canonicalPlayerLocation(oldId,id),null)
  }
})
