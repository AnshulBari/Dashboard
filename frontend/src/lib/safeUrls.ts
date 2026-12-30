const CONTROL_OR_BACKSLASH = /[\u0000-\u001f\u007f\\]/
const CATALOG_PROFILE_PATH = /^\/(?:players|competitions)\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/?$/i

/** Provider metadata is text, including URL fields; never allow executable schemes. */
export function safeExternalUrl(value: unknown): string | undefined {
  if (typeof value !== 'string' || CONTROL_OR_BACKSLASH.test(value)) return undefined
  try {
    const url = new URL(value)
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return undefined
    return url.href
  } catch {
    return undefined
  }
}

export function externalLinkProps(value: unknown) {
  return { href: safeExternalUrl(value), target: '_blank', rel: 'noopener noreferrer' } as const
}

/** Suggestions may select a catalog profile, never an external or executable URL. */
export function internalCatalogHref(value: unknown): string | null {
  if (typeof value !== 'string' || CONTROL_OR_BACKSLASH.test(value)) return null
  const path = value.split(/[?#]/, 1)[0]
  if (!CATALOG_PROFILE_PATH.test(path)) return null
  try {
    const url = new URL(value, 'https://crease.invalid')
    if (url.origin !== 'https://crease.invalid' || url.pathname !== path) return null
    return `${url.pathname}${url.search}${url.hash}`
  } catch {
    return null
  }
}
