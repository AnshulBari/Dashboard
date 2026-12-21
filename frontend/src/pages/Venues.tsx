import { Link, useOutletContext } from 'react-router-dom'
import { useVenueList } from '@/hooks/useQueries'
import PageHeader from '@/components/PageHeader'
import { dedupeVenueCards } from '@/lib/catalogPresentation'
import { Skeleton } from '@/components/ui/Skeleton'
import ErrorCard from '@/components/ui/ErrorCard'
import EmptyState from '@/components/ui/EmptyState'

interface PageContext { format: string }

export default function Venues() {
  const { format } = useOutletContext<PageContext>()
  const venues = useVenueList({ format, limit: 100 })
  const venueList = dedupeVenueCards(venues.data?.venues || [])

  return (
    <div className="space-y-5">
      <PageHeader title="Venues" subtitle={format === 'T20' ? 'IPL ground conditions across available catalog editions.' : 'Scoring conditions and chasing outcomes from available catalog matches.'}
        controls={<p className="text-sm text-gray-400">{venues.isLoading ? '—' : venueList.length} grounds shown</p>} />
      <p className="text-xs text-gray-400">First-innings average is the mean recorded score; chase win rate counts wins from completed chases. Known ground aliases are grouped using one catalog record, without adding overlapping totals.</p>

      {venues.isLoading ? (
        <div className="catalog-grid grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {Array.from({ length: 12 }).map((_, i) => (
            <div key={i} className="card-solid p-4 min-h-[156px] space-y-4"><Skeleton className="h-5 w-3/4" /><Skeleton className="h-4 w-1/2" /><div className="grid grid-cols-2 gap-3"><Skeleton className="h-10" /><Skeleton className="h-10" /></div></div>
          ))}
        </div>
      ) : venues.isError ? (
        <ErrorCard message="Failed to load venues" onRetry={() => venues.refetch()} />
      ) : venueList.length > 0 ? (
        <div className="catalog-grid grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {venueList.map(venue => (
            <Link
              key={venue.id}
              to={`/venues/${venue.id}${format === 'International' ? '' : `?format=${format}`}`}
              className="catalog-card card-solid p-4 min-h-[156px] hover:bg-white/[0.04] transition-all duration-200 group"
            >
              <div className="flex items-start justify-between mb-3">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-semibold text-gray-200 break-words group-hover:text-emerald-400 transition-colors">{venue.name}</p>
                  <p className="text-xs text-gray-400">{[venue.city, venue.country].filter(Boolean).join(', ') || 'Location not recorded'}</p>
                </div>
                <div className="text-right ml-2">
                  <p className="text-sm font-bold text-gray-300 tabular-nums">{venue.total_matches?.toLocaleString() ?? '—'}</p>
                  <p className="text-xs text-gray-400">matches</p>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <p className="text-xs text-gray-400">1st innings avg</p>
                  <p className="text-sm font-semibold text-gray-300 tabular-nums">{venue.avg_first_innings_score?.toFixed(0) ?? '—'}</p>
                </div>
                <div>
                  <p className="text-xs text-gray-400">Chase win rate</p>
                  <p className="text-sm font-semibold text-gray-300 tabular-nums">{venue.chasing_win_pct == null ? '—' : `${venue.chasing_win_pct.toFixed(1)}%`}</p>
                </div>
              </div>
            </Link>
          ))}
        </div>
      ) : (
        <EmptyState title="No venues found" message="Try adjusting your format filter." />
      )}
    </div>
  )
}
