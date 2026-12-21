export const FORMATS = [
  { value: 'International', label: 'INTL' },
  { value: 'T20I', label: 'T20I' },
  { value: 'ODI', label: 'ODI' },
  { value: 'Test', label: 'TEST' },
  { value: 'T20', label: 'IPL' },
] as const

export type CricketFormat = typeof FORMATS[number]['value']

export function normalizeFormat(value: string | null | undefined): CricketFormat {
  const key = value?.trim().toLowerCase()
  if (key === 'intl' || key === 'international') return 'International'
  if (key === 'ipl' || key === 't20') return 'T20'
  return FORMATS.find(item => item.value.toLowerCase() === key)?.value || 'International'
}

export function pageFormat(path: string, value?: string | null): CricketFormat {
  const normalized = normalizeFormat(value)
  if (path === '/matches' && normalized === 'T20') return 'T20I'
  if (path === '/rankings' || path === '/competitions') {
    return normalized === 'ODI' || normalized === 'T20I' ? normalized : normalized === 'T20' ? 'T20I' : 'Test'
  }
  return hasFormatFilter(path) ? normalized : 'International'
}

export function hasFormatFilter(path: string): boolean {
  return path === '/' || path === '/matches' || path === '/matchups'
    || /^\/(players|teams|venues)(\/[^/]+)?$/.test(path)
}

export function formatParams(params: URLSearchParams, format: CricketFormat): URLSearchParams {
  const next = new URLSearchParams(params)
  if (format === 'International') next.delete('format')
  else next.set('format', format.toLowerCase())
  return next
}
