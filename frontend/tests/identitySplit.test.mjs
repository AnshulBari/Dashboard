import assert from 'node:assert/strict'
import test from 'node:test'
import { identityProfileHref, identitySplitChoices } from '../src/lib/identitySplit.ts'

const anchor='11111111-2222-4333-8444-555555555555'
const duan='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
const dollin='12345678-1234-4234-8234-123456789abc'
const review={status:'identity_split',message:'Choose the intended player.',profiles:[
  {id:duan,name:'Duan Jansen',country:'South Africa',role:'bowler',formats:['ODI','T20I','T20']},
  {id:dollin,name:'Dollin Jansen',country:'Isle of Man',role:'allrounder',formats:['T20I']},
]}

test('reviewed split identities keep their published names, countries and supported formats',()=>{
  const choices=identitySplitChoices(review,'T20I',anchor)
  assert.deepEqual(choices.map(p=>[p.name,p.country,p.href]),[
    ['Duan Jansen','South Africa',`/players/${duan}?format=T20I`],
    ['Dollin Jansen','Isle of Man',`/players/${dollin}?format=T20I`],
  ])
  assert.equal(choices[0].role,'bowler')
  assert.deepEqual(choices[1].formats,['T20I'])
})

test('two people with identical published names remain separate country-labelled choices',()=>{
  const sameNames={...review,profiles:[
    {...review.profiles[0],name:'Usman Khan',country:'Pakistan'},
    {...review.profiles[1],name:'Usman Khan',country:'France'},
  ]}
  const choices=identitySplitChoices(sameNames,'ODI',anchor)
  assert.deepEqual(choices.map(p=>[p.id,p.name,p.country,p.href]),[
    [duan,'Usman Khan','Pakistan',`/players/${duan}?format=ODI`],
    [dollin,'Usman Khan','France',`/players/${dollin}`],
  ])
})

test('unsupported ODI, Test and IPL selections fall back to the default international view',()=>{
  for(const format of ['ODI','Test','T20']) {
    const choices=identitySplitChoices(review,format,anchor)
    assert.equal(choices[1].href,`/players/${dollin}`)
    assert.equal(choices[0].href,format==='Test'?`/players/${duan}`:`/players/${duan}?format=${format}`)
  }
  assert.deepEqual(identitySplitChoices(review,'International',anchor).map(p=>p.href),[
    `/players/${duan}`,`/players/${dollin}`,
  ])
})

test('profile URLs normalize UUIDs and never use untrusted path or format fragments',()=>{
  assert.equal(identityProfileHref(duan.toUpperCase(),['ODI'],'ODI'),`/players/${duan}?format=ODI`)
  for(const id of [null,undefined,'','D Jansen','18523','https://example.com','../players/1',`${duan}?format=ODI`,`${duan}/extra`]) {
    assert.equal(identityProfileHref(id,['ODI'],'ODI'),null)
  }
  for(const format of ['odi','ODI&next=https://example.com','../teams','International',undefined]) {
    assert.equal(identityProfileHref(duan,['ODI'],format),`/players/${duan}`)
  }
  assert.equal(identityProfileHref(duan,'ODI','ODI'),`/players/${duan}`)
})

test('ordinary unresolved holds do not become a chooser or guess a preferred identity',()=>{
  for(const value of [undefined,null,{}, {...review,status:'under_review'}, {...review,profiles:undefined}, {...review,profiles:review.profiles.slice(0,1)}]) {
    assert.deepEqual(identitySplitChoices(value,'ODI',anchor),[])
  }
})

test('malformed, duplicate and self-referential alternatives cannot create a false split',()=>{
  const malformed=[null,{}, {...review.profiles[1],id:anchor},{...review.profiles[1],id:duan.toUpperCase()},
    {...review.profiles[1],name:' '},{...review.profiles[1],formats:'T20I'},
    {...review.profiles[1],formats:['javascript:alert(1)']},{...review.profiles[1],id:'https://example.com'}]
  assert.deepEqual(identitySplitChoices({...review,profiles:[review.profiles[0],...malformed]},'ODI',anchor),[])
  const choices=identitySplitChoices({...review,profiles:[...malformed,...review.profiles,
    {...review.profiles[0],formats:['ODI','ODI','unknown']} ]},'ODI',anchor)
  assert.equal(choices.length,2)
  assert.equal(new Set(choices.map(p=>p.id)).size,2)
})
