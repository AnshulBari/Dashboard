import { Link } from 'react-router-dom'
import type { RecentCoverage } from '@/lib/api'
import { recentCoverageText } from '@/lib/recentCoverage'

/** Uses the leaderboard's response: no extra request or render-time audit. */
export default function RecentCoverageNotice({ coverage, compact = false }: {
  coverage?: RecentCoverage | null
  compact?: boolean
}) {
  const text = recentCoverageText(coverage)
  return (
    <aside aria-label="Recent match coverage" className={`${compact ? 'border-t border-white/[.06] px-4 py-2' : 'card-solid px-4 py-3'} text-xs leading-relaxed`}>
      <p className="text-gray-300">{text.summary}</p>
      {text.warning && <p className="mt-1 text-amber-300" role="note">{text.warning}</p>}
      <p className="mt-1 text-gray-400">{text.caveat}</p>
      <details className="text-gray-400">
        <summary className="flex min-h-[44px] cursor-pointer items-center text-brand-400">Coverage details</summary>
        <div className="space-y-2 pb-2">
          {coverage && <p>{coverage.window.start} to {coverage.window.end}. {coverage.checked_at ? `Source index checked ${coverage.checked_at.slice(0, 10)}.` : 'Source index check date unavailable.'}</p>}
          {coverage?.latest_source_match_date && <p>Latest indexed match: {coverage.latest_source_match_date}.</p>}
          {(coverage?.classified_matches || 0) > 0 && <p>{coverage!.classified_matches.toLocaleString()} indexed unofficial {coverage!.classified_matches === 1 ? 'fixture is' : 'fixtures are'} excluded from official statistics.</p>}
          <Link to="/coverage" className="inline-flex min-h-[44px] items-center text-brand-400 underline">View catalog coverage</Link>
        </div>
      </details>
    </aside>
  )
}
