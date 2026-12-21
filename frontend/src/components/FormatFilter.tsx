import { useLocation, useOutletContext } from 'react-router-dom'
import { FORMATS, type CricketFormat } from '@/lib/formats'

export interface PageContext {
  format: CricketFormat
  setFormat: (format: CricketFormat) => void
  formatFilter: boolean
}

export default function FormatFilter({ label = 'Format' }: { label?: string }) {
  const { format, setFormat, formatFilter } = useOutletContext<PageContext>()
  const { pathname } = useLocation()
  if (!formatFilter) return null
  return <div className="page-format-control">
    <span className="filter-label">{label}</span>
    <div className="format-switch" role="group" aria-label="Match format filter">
      {FORMATS.filter(item => pathname !== '/matches' || item.value !== 'T20').map(item => <button type="button" key={item.value}
        onClick={() => setFormat(item.value)} aria-pressed={format === item.value}
        className={format === item.value ? 'active' : ''}
        title={item.value === 'International' ? 'Full Member internationals: Tests, ODIs and T20Is' : item.value === 'T20' ? 'Indian Premier League' : item.value}>
        {item.label}
      </button>)}
    </div>
  </div>
}
