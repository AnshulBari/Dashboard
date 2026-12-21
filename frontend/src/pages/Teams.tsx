import { Link, useOutletContext } from 'react-router-dom'
import { useTeamList } from '@/hooks/useQueries'
import PageHeader from '@/components/PageHeader'
import { hasTeamStatistics } from '@/lib/catalogPresentation'
import { Skeleton } from '@/components/ui/Skeleton'
import ErrorCard from '@/components/ui/ErrorCard'
import EmptyState from '@/components/ui/EmptyState'
import CountryFlag from '@/components/ui/CountryFlag'

interface PageContext { format: string }

export default function Teams() {
  const { format } = useOutletContext<PageContext>()
  const isInternational = format !== 'T20'
  const teams = useTeamList({
    format,
    limit: 100,
    full_members_only: isInternational,
  })
  const teamList = (teams.data?.teams || []).filter(hasTeamStatistics)

  return (
    <div className="space-y-5">
      <PageHeader title="Teams" subtitle={isInternational ? 'Full Member teams with recorded catalog statistics in the selected format.' : 'Franchise teams with recorded catalog IPL statistics across available editions.'}
        controls={<p className="text-sm text-gray-400">{teams.isLoading ? '—' : teamList.length} teams · Available career matches</p>} />
      <p className="text-xs text-gray-400">Win rate is wins divided by catalog matches. Draws, ties and no-results remain in the match total. Teams without recorded statistics are omitted.</p>

      {teams.isLoading ? (
        <div className="catalog-grid grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {Array.from({ length: 12 }).map((_, i) => (
            <div key={i} className="card-solid p-4 min-h-[172px] space-y-4"><div className="flex gap-3"><Skeleton className="h-10 w-10 rounded-full shrink-0" /><div className="flex-1 space-y-2"><Skeleton className="h-5 w-3/4" /><Skeleton className="h-4 w-1/2" /></div></div><div className="grid grid-cols-4 gap-2"><Skeleton className="h-10" /><Skeleton className="h-10" /><Skeleton className="h-10" /><Skeleton className="h-10" /></div></div>
          ))}
        </div>
      ) : teams.isError ? (
        <ErrorCard message="Failed to load teams" onRetry={() => teams.refetch()} />
      ) : teamList.length > 0 ? (
        <div className="catalog-grid grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {teamList.map((team, idx) => (
            <Link
              key={team.id}
              to={`/teams/${team.id}${format === 'International' ? '' : `?format=${format}`}`}
              className="catalog-card card-solid p-4 min-h-[172px] hover:bg-white/[0.04] transition-all duration-200 group"
            >
              <div className="flex items-center gap-3 mb-3">
                <span className="text-xs font-semibold text-gray-400 w-4 shrink-0">{idx + 1}</span>
                <CountryFlag team={team.name} />
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-semibold text-gray-200 break-words group-hover:text-emerald-400 transition-colors">{team.name}</p>
                  <p className="text-xs text-gray-400">{team.short_name || team.country || '—'}</p>
                </div>
              </div>
              <div className="grid grid-cols-4 gap-2 mt-3 tabular-nums">
                <div>
                  <p className="text-xs text-gray-400">Played</p>
                  <p className="text-sm font-semibold text-gray-300">{team.matches?.toLocaleString() ?? '—'}</p>
                </div>
                <div>
                  <p className="text-xs text-gray-400">Won</p>
                  <p className="text-sm font-semibold text-emerald-400">{team.wins?.toLocaleString() ?? '—'}</p>
                </div>
                <div>
                  <p className="text-xs text-gray-400">Lost</p>
                  <p className="text-sm font-semibold text-gray-300">{team.losses?.toLocaleString() ?? '—'}</p>
                </div>
                <div><p className="text-xs text-gray-400">Win rate</p><p className="text-sm font-semibold text-gray-300">{team.win_rate == null ? '—' : `${team.win_rate.toFixed(0)}%`}</p></div>
              </div>
              {team.win_rate != null && (
                <div className="mt-3 h-1.5 bg-white/5 rounded-full overflow-hidden">
                  <div className="h-full bg-emerald-500/60 rounded-full transition-all duration-500" style={{ width: `${Math.min(team.win_rate, 100)}%` }} />
                </div>
              )}
            </Link>
          ))}
        </div>
      ) : (
        <EmptyState title="No team statistics for this format" message="Choose another format to see teams with recorded matches." />
      )}
    </div>
  )
}
