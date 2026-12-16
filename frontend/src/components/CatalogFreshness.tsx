import { Clock3, Database, RefreshCw } from 'lucide-react'
import { useCatalogStatus } from '@/hooks/useQueries'
import { Link } from 'react-router-dom'

function matchDate(value: string | null): string | null {
  if (!value) return null
  const date = new Date(`${value.slice(0, 10)}T12:00:00Z`)
  return Number.isNaN(date.getTime()) ? null : new Intl.DateTimeFormat(undefined, {
    day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
  }).format(date)
}

function checkTime(value: string | null): string | null {
  if (!value) return null
  const iso = /(?:Z|[+-]\d{2}:\d{2})$/i.test(value) ? value : `${value}Z`
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? null : new Intl.DateTimeFormat(undefined, {
    day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
  }).format(date)
}

export default function CatalogFreshness({ className = '' }: { className?: string }) {
  const status = useCatalogStatus()
  const data = status.data
  const latestDate = matchDate(data?.latest_match_date || null)
  const lastCheck = checkTime(data?.last_success_at || null)
  const hasAttempt = Boolean(data?.last_attempt_at)
  const updateNote = hasAttempt && data?.last_status === 'failed'
    ? 'Latest update check failed; showing the last verified catalog'
    : hasAttempt && data?.last_status === 'delayed'
      ? 'Next source check is overdue'
      : hasAttempt && data?.last_status === 'running'
        ? 'Checking published scorecards'
        : (data?.pending_review || 0) > 0
          ? 'Some published scorecards still need review'
          : data?.batch_pending
            ? 'More published scorecards are queued for the next check'
            : null

  return (
    <aside aria-label="Historical catalog coverage" className={`card-solid px-4 py-3 ${className}`}>
      <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          <span className="flex items-center gap-2 text-xs font-semibold text-gray-200">
            <Database className="h-3.5 w-3.5 text-brand-400" aria-hidden="true" />
            Historical catalog
          </span>
          <span className="text-[11px] text-gray-400">
            {latestDate ? `Latest match: ${latestDate}` : status.isLoading ? 'Checking coverage…' : 'Match coverage unavailable'}
          </span>
          {lastCheck && <span className="text-[11px] text-gray-400">Checked {lastCheck}</span>}
        </div>
        {data ? (
          <details className="text-[11px] text-gray-400">
            <summary className="cursor-pointer font-medium text-brand-400">Coverage and updates</summary>
            <div className="mt-3 max-w-xl space-y-2 leading-relaxed">
              <p>{data.coverage.scope}. Formats: {data.coverage.formats.map((format) => format === 'T20' ? 'IPL' : format).join(', ')}.</p>
              <p>{data.coverage.career_totals || 'Totals reflect available source matches; historical careers may be incomplete.'}</p>
              {data.coverage.advanced_analytics && <p>Advanced ball-by-ball metrics have separate historical coverage.</p>}
              <p className="flex items-start gap-1.5">
                <Clock3 className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                <span>{lastCheck ? `Last successful source check: ${lastCheck}.` : 'A successful source check has not been recorded yet.'}</span>
              </p>
              {hasAttempt && data.last_status !== 'not_configured' && <p>{data.update_schedule}.</p>}
              <p>Historical source: {data.source}. {data.source_delay_notice}</p>
              <Link to="/coverage" className="inline-block text-brand-400 underline">View coverage by format, year and tournament</Link>
              {data.pending_review > 0 && <p>{data.pending_review} published scorecard{data.pending_review === 1 ? '' : 's'} awaiting review.</p>}
            </div>
          </details>
        ) : status.isError ? (
          <button type="button" className="flex items-center gap-1 text-[11px] text-gray-400" onClick={() => status.refetch()} aria-label="Retry catalog coverage check">
            <RefreshCw className="h-3 w-3" aria-hidden="true" /> Retry coverage check
          </button>
        ) : null}
      </div>
      {updateNote && <p role="status" className="mt-2 text-[11px] text-amber-400">{updateNote}.</p>}
    </aside>
  )
}
