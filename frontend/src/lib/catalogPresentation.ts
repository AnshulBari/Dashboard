/** Only collapse known same-ground spellings. Never add together their totals:
 * historical records can overlap, so the best populated record represents a
 * ground until source reconciliation can establish disjoint scorecards. */
interface VenueIdentity {
  id: string
  name: string
  city?: string | null
  country?: string | null
  total_matches?: number | null
}

function key(value?: string | null) {
  return (value || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
    .toLowerCase().replace(/['’]/g, '').replace(/[^a-z0-9]+/g, ' ').trim()
}

export function venueDisplayKey(venue: VenueIdentity): string {
  const name = key(venue.name)
  const country = key(venue.country)
  if ((!country || country === 'bangladesh')
    && /^(?:shere bangla|sher e bangla|sher bangla) national (?:cricket )?stadium(?: (?:mirpur|dhaka)(?: (?:mirpur|dhaka))?)?$/.test(name)) {
    return 'known:shere-bangla-national-stadium-mirpur'
  }
  if ((!country || country === 'zimbabwe') && /^queens sports club(?: bulawayo)?$/.test(name)) {
    return 'known:queens-sports-club-bulawayo'
  }
  // Equal names in different cities/countries are not necessarily one ground.
  return `${name}|${key(venue.city)}|${country}`
}

export function dedupeVenueCards<T extends VenueIdentity>(venues: readonly T[]): T[] {
  const grounds = new Map<string, T>()
  for (const venue of venues) {
    const identity = venueDisplayKey(venue)
    const selected = grounds.get(identity)
    const quality = (record: T) => [record.total_matches || 0,
      Number(Boolean(record.city)) + Number(Boolean(record.country))] as const
    if (!selected || quality(venue)[0] > quality(selected)[0]
      || (quality(venue)[0] === quality(selected)[0] && quality(venue)[1] > quality(selected)[1])) {
      grounds.set(identity, venue)
    }
  }
  return Array.from(grounds.values())
}

export function hasTeamStatistics(team: { matches?: number | null }): boolean {
  return typeof team.matches === 'number' && Number.isFinite(team.matches) && team.matches > 0
}
