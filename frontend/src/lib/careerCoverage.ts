import type { CareerCoverage } from './api'

export interface CareerSourceGroup {
  name: string
  url: string
  formats: string[]
  checkedAt: string | null
}

/** One attribution per source page, with the oldest known check in that group. */
export function groupCareerSources(sources: CareerCoverage['sources'] = []): CareerSourceGroup[] {
  const groups = new Map<string, CareerSourceGroup>()
  for (const source of sources) {
    const checkedAt = source.checked_at && Number.isFinite(Date.parse(source.checked_at))
      ? source.checked_at : null
    const format = source.format === 'T20' ? 'IPL' : source.format
    const existing = groups.get(source.url)
    if (!existing) {
      groups.set(source.url, { name: source.name, url: source.url, formats: [format], checkedAt })
      continue
    }
    if (!existing.formats.includes(format)) existing.formats.push(format)
    if (!checkedAt || !existing.checkedAt) existing.checkedAt = null
    else if (Date.parse(checkedAt) < Date.parse(existing.checkedAt)) existing.checkedAt = checkedAt
  }
  return [...groups.values()]
}
