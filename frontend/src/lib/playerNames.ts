/** Display published names and follow server-verified profile identities only. */
export interface PlayerNameFields {
  display_name?: string | null
  full_name?: string | null
  name?: string | null
  canonical_name?: string | null
}

export function playerDisplayName(player: PlayerNameFields | null | undefined): string {
  for (const value of [player?.display_name, player?.full_name, player?.name, player?.canonical_name]) {
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return 'Unknown player'
}

const PLAYER_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

/** Preserve an explicitly selected format, other query state and the fragment.
 * No surname/initial expansion or fuzzy identity decision belongs in the UI.
 */
export function canonicalPlayerLocation(
  requestedId: string,
  canonicalId?: string | null,
  search = '',
  hash = '',
): { pathname: string; search: string; hash: string } | null {
  if (!canonicalId || !PLAYER_UUID.test(canonicalId)) return null
  const normalizedId = canonicalId.toLowerCase()
  if (requestedId === normalizedId) return null
  return { pathname: `/players/${normalizedId}`, search, hash }
}
