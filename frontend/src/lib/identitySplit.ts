/** Display only server-reviewed identities; never resolve initials in the UI. */
const PLAYER_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const STAT_FORMATS = new Set(['Test', 'ODI', 'T20I', 'T20'])

export interface IdentitySplitChoice {
  id: string
  name: string
  country?: string
  role?: string
  formats: string[]
  href: string
}

/** An unsupported format opens the ordinary international career view. */
export function identityProfileHref(id: unknown, formats: unknown, activeFormat: unknown = 'International'): string | null {
  if (typeof id !== 'string' || !PLAYER_UUID.test(id)) return null
  const profilePath = `/players/${id.toLowerCase()}`
  return typeof activeFormat === 'string' && STAT_FORMATS.has(activeFormat)
    && Array.isArray(formats) && formats.includes(activeFormat)
    ? `${profilePath}?format=${activeFormat}` : profilePath
}

export function identitySplitChoices(review: unknown, activeFormat: string, anchorId?: string): IdentitySplitChoice[] {
  if (!review || typeof review !== 'object' || !('status' in review) || review.status !== 'identity_split'
    || !('profiles' in review) || !Array.isArray(review.profiles)) return []
  const choices: IdentitySplitChoice[] = []
  const seen = new Set<string>()
  for (const profile of review.profiles) {
    if (!profile || typeof profile !== 'object' || typeof profile.name !== 'string' || !profile.name.trim()
      || !Array.isArray(profile.formats)) continue
    const formats = [...new Set(profile.formats.filter((format: unknown): format is string =>
      typeof format === 'string' && STAT_FORMATS.has(format)))] as string[]
    const href = identityProfileHref(profile.id, formats, activeFormat)
    if (!href || !formats.length) continue
    const id = profile.id.toLowerCase()
    if (id === anchorId?.toLowerCase() || seen.has(id)) continue
    seen.add(id)
    choices.push({
      id, name: profile.name.trim(), formats, href,
      ...(typeof profile.country === 'string' && profile.country.trim() ? { country: profile.country.trim() } : {}),
      ...(typeof profile.role === 'string' && profile.role.trim() ? { role: profile.role.trim() } : {}),
    })
  }
  // A single malformed/duplicate alternative must not look like a completed split.
  return choices.length >= 2 ? choices : []
}
