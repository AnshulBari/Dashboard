import { memo, useEffect, useRef, useState } from 'react'
import { Link, useOutletContext, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Search, X } from 'lucide-react'
import { playerApi, queryKeys } from '@/lib/api'
import PageHeader from '@/components/PageHeader'
import { Skeleton } from '@/components/ui/Skeleton'
import ErrorCard from '@/components/ui/ErrorCard'
import EmptyState from '@/components/ui/EmptyState'
import PlayerPortrait from '@/components/ui/PlayerPortrait'
import type { PlayerRow } from '@/lib/api'
interface PageContext { format: string }

export default function Players() {
  const { format } = useOutletContext<PageContext>()
  const isIpl = format === 'T20'
  const [searchParams, setSearchParams] = useSearchParams()
  const searchInput = useRef<HTMLInputElement>(null)
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [debouncedSearch, setDebouncedSearch] = useState(search)
  const [sortBy, setSortBy] = useState('impact_score')

  useEffect(() => {
    setSearch(searchParams.get('search') || '')
  }, [searchParams])

  useEffect(() => {
    const timeout = window.setTimeout(() => setDebouncedSearch(search.trim()), 250)
    return () => window.clearTimeout(timeout)
  }, [search])

  const params = {
    format,
    search: debouncedSearch || undefined,
    sort_by: sortBy,
    limit: 50,
    full_members_only: !isIpl,
    recent_only: !isIpl && !debouncedSearch,
    competition: isIpl ? 'Indian Premier League' : undefined,
    season: isIpl ? 'latest' : undefined,
  }
  const players = useQuery({
    queryKey: queryKeys.player.list(params as unknown as Record<string, string>),
    queryFn: () => playerApi.list(params),
    staleTime: 5 * 60 * 1000,
    // Preserve visible search/sort results while the next request is pending.
    // A format change needs its own data so the old format is never relabelled.
    placeholderData: (previous, previousQuery) => {
      const previousParams = previousQuery?.queryKey[2] as { format?: string } | undefined
      return previousParams?.format === format ? previous : undefined
    },
  })
  const pending = search.trim() !== debouncedSearch || players.isFetching
  const clearSearch = () => {
    setSearch('')
    setDebouncedSearch('')
    const next = new URLSearchParams(searchParams)
    next.delete('search')
    setSearchParams(next, { replace: true })
    searchInput.current?.focus()
  }

  const playerList = players.data?.players || []
  const recentStats = players.data?.impact_context
    ? players.data.impact_context === 'recent'
    : !debouncedSearch
  const impactLabel = isIpl ? 'Season impact' : recentStats ? '18-month impact' : 'Career impact'
  const statsWindow = players.data?.window
  // The API also resolves registered source-name aliases. A second local
  // substring filter would incorrectly remove those canonical search results.
  const filtered = playerList

  return (
    <div className="space-y-5">
      <PageHeader title="Players"
        subtitle={isIpl ? `${players.data?.season?.name || 'Latest'} IPL season performers, with their teams from that edition.` : debouncedSearch ? 'Search across Full Member player history.' : 'Players from the 12 Test-playing nations, ranked across the last 18 months.'}
        controls={<p className="text-sm text-gray-400">{players.data?.total?.toLocaleString() ?? '—'} players{isIpl && debouncedSearch ? ' · Searching this IPL season' : ''}</p>} />

      {/* Search + Sort */}
      <div className="card-solid p-4 flex flex-col sm:flex-row gap-3">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-gray-500" />
          <input
            ref={searchInput}
            type="text"
            placeholder="Search players..."
            aria-label="Search players"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="form-input pl-10 pr-12 min-h-11"
          />
          {search && <button type="button" onClick={clearSearch} aria-label="Clear player search" className="absolute right-0 top-0 inline-flex h-11 w-11 items-center justify-center text-gray-400 hover:text-white"><X size={16} /></button>}
        </div>
        <select
          value={sortBy}
          onChange={(e) => setSortBy(e.target.value)}
          className="form-select w-full sm:w-40"
          aria-label="Sort players"
        >
          <option value="impact_score">{impactLabel}</option>
          <option value="batting_average">Batting Average</option>
          <option value="strike_rate">Strike Rate</option>
          <option value="career_runs">{isIpl ? 'Season runs' : recentStats ? '18-month runs' : 'Career runs'}</option>
          <option value="career_wickets">{isIpl ? 'Season wickets' : recentStats ? '18-month wickets' : 'Career wickets'}</option>
        </select>
      </div>

      <p className="text-xs text-gray-400">
        {isIpl ? `Statistics cover the ${players.data?.season?.name || 'latest available'} IPL edition only. Search stays within this season; open a profile for the player's international career.` : recentStats
          ? `Statistics cover the same 18-month period${statsWindow ? `: ${statsWindow.start} to ${statsWindow.end}` : ''}, with at least three matches played. Open a profile for career statistics and career impact.`
          : 'Search results show career statistics and career impact.'}
      </p>
      <p role="status" className="min-h-5 text-xs text-gray-400">{pending ? 'Updating results…' : `${filtered.length} players shown`}</p>

      {/* Player Grid */}
      <section aria-label="Player results" aria-busy={pending}>
      {players.isLoading ? (
        <div className="catalog-grid grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {Array.from({ length: 12 }).map((_, i) => (
            <div key={i} className="card-solid p-4 min-h-[156px] space-y-4">
              <div className="flex gap-3"><Skeleton className="h-10 w-10 rounded-full shrink-0" /><div className="flex-1 space-y-2"><Skeleton className="h-5 w-3/4" /><Skeleton className="h-4 w-1/2" /></div></div>
              <div className="grid grid-cols-3 gap-3"><Skeleton className="h-10" /><Skeleton className="h-10" /><Skeleton className="h-10" /></div>
            </div>
          ))}
        </div>
      ) : players.isError ? (
        <ErrorCard message="Failed to load players" onRetry={() => players.refetch()} />
      ) : filtered.length > 0 ? (
        <PlayerGrid players={filtered} format={format} recentStats={recentStats} impactLabel={impactLabel} />
      ) : (
        <EmptyState title="No players found" message={isIpl ? 'No matching players in this IPL edition. Clear the search to return to season performers.' : 'Try another player name or clear the search to return to recent performers.'}
          action={search ? <button type="button" className="btn-primary min-h-11" onClick={clearSearch}>Clear search</button> : undefined} />
      )}
      </section>
    </div>
  )
}

// Keep keystrokes in the search field from rerendering every player portrait
// and statistics card before the debounced query changes.
const PlayerGrid = memo(function PlayerGrid({ players, format, recentStats, impactLabel }: {
  players: PlayerRow[]
  format: string
  recentStats: boolean
  impactLabel: string
}) {
  return (
    <div className="catalog-grid grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
      {players.map((player) => (
        <Link
          key={player.id}
          to={`/players/${player.id}${format === 'International' || format === 'T20' ? '' : `?format=${format}`}`}
          className="catalog-card card-solid p-4 min-h-[156px] hover:bg-white/[0.04] transition-all duration-200 group"
        >
          <div className="flex items-start justify-between mb-2">
            <div className="flex min-w-0 items-center gap-3">
              <PlayerPortrait name={player.name} fullName={player.full_name} imageUrl={player.image_url} size="sm" />
              <div className="min-w-0">
                <p className="text-sm font-semibold text-gray-200 break-words group-hover:text-emerald-400 transition-colors">
                  {player.full_name || player.name}
                </p>
                <p className="text-xs text-gray-400 break-words">
                  {player.team_name || player.country || '—'}
                </p>
              </div>
            </div>
            {player.impact_score != null && (
              <span title={`${impactLabel}: ${player.impact_score.toFixed(1)} / 100${player.impact_details?.description ? `. ${player.impact_details.description}` : ''}`} aria-label={`${impactLabel}: ${player.impact_score.toFixed(1)} out of 100`} className="impact-pill">
                {player.impact_score.toFixed(0)}
              </span>
            )}
          </div>
          <div className="grid grid-cols-3 gap-2 mt-3">
            <div>
              <p className="text-xs text-gray-400">Average</p>
              <p className="text-xs font-semibold text-gray-300">{player.batting_average?.toFixed(1) ?? '—'}</p>
            </div>
            <div>
              <p className="text-xs text-gray-400">Strike rate</p>
              <p className="text-xs font-semibold text-gray-300">{player.strike_rate?.toFixed(1) ?? '—'}</p>
            </div>
            <div>
              <p className="text-xs text-gray-400">{format === 'T20' ? 'Season runs' : recentStats ? '18m runs' : 'Career runs'}</p>
              <p className="text-xs font-semibold text-gray-300">{player.career_runs?.toLocaleString() ?? '—'}</p>
            </div>
          </div>
        </Link>
      ))}
    </div>
  )
})
