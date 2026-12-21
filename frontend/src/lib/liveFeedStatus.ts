/** Host refresh timing is separate from the provider's score-update timestamp. */
export function shouldRefreshFeed(inView: boolean, visible: boolean, requestedAt: number, now: number, interval: number): boolean {
  return inView && visible && now - requestedAt >= interval
}

/** Describe when this iframe finished loading, never when a score changed. */
export function feedLoadedLabel(loadedAt: number | null, now: number): string {
  if (loadedAt == null) return 'Waiting for the live feed'
  const seconds = Math.max(0, Math.floor((now - loadedAt) / 1000))
  if (seconds < 5) return 'Feed loaded just now'
  if (seconds < 60) return `Feed loaded ${seconds}s ago`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `Feed loaded ${minutes}m ago`
  return `Feed loaded ${Math.floor(minutes / 60)}h ago`
}
