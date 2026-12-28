import { memo, useEffect, useState } from 'react'
import { Link, useOutletContext, useSearchParams } from 'react-router-dom'
import { Users, Search } from 'lucide-react'
import { usePlayerList } from '@/hooks/useQueries'
import { Skeleton } from '@/components/ui/Skeleton'
import ErrorCard from '@/components/ui/ErrorCard'
import EmptyState from '@/components/ui/EmptyState'
import PlayerPortrait from '@/components/ui/PlayerPortrait'
import PageFormatFilter from '@/components/ui/PageFormatFilter'
import RecentCoverageNotice from '@/components/RecentCoverageNotice'
import type { PlayerRow } from '@/lib/api'
import { displayPlayerMetric, playerCardMetrics, playerProfileHref, playerSortOrder, validPlayerSort } from '@/lib/playerCardMetrics'
import type { PlayerSort } from '@/lib/playerCardMetrics'
import type { ImpactContext } from '@/lib/api'
interface PageContext { format: string; setFormat: (format: string) => void }

export default function Players() {
  const { format, setFormat } = useOutletContext<PageContext>()
  const [searchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [debouncedSearch, setDebouncedSearch] = useState(search)
  const [sortBy, setSortBy] = useState<PlayerSort>(() => validPlayerSort(searchParams.get('sort')))

  useEffect(() => {
    setSearch(searchParams.get('search') || '')
  }, [searchParams])

  useEffect(() => {
    const timeout = window.setTimeout(() => setDebouncedSearch(search.trim()), 250)
    return () => window.clearTimeout(timeout)
  }, [search])

  const isIplSeason = format === 'T20' && !debouncedSearch
  const players = usePlayerList({
    format,
    search: debouncedSearch || undefined,
    sort_by: sortBy,
    sort_order: playerSortOrder(sortBy),
    limit: 50,
    full_members_only: !isIplSeason,
    recent_only: !debouncedSearch && !isIplSeason,
    competition: isIplSeason ? 'IPL' : undefined,
    season: isIplSeason ? 'latest' : undefined,
  })

  const playerList = players.data?.players || []
  const statsContext = players.data?.impact_context || (debouncedSearch ? 'career' : isIplSeason ? 'season' : 'recent')
  const recentStats = statsContext === 'recent'
  const scopeLabel = recentStats ? '18-month' : statsContext === 'season' ? 'Season' : 'Career'
  const impactLabel = `${scopeLabel} impact`
  const statsWindow = players.data?.window
  // The API also resolves registered source-name aliases. A second local
  // substring filter would incorrectly remove those canonical search results.
  const filtered = playerList

  return (
    <div className="space-y-5">
      <div className="page-header">
        <div>
          <h1 className="page-title flex items-center gap-2">
            <Users className="h-5 w-5 text-emerald-400" />
            Players
          </h1>
          <p className="page-subtitle">
            {debouncedSearch ? 'Search across Full Member player history' : isIplSeason ? 'Players ranked within the latest IPL season' : 'Players from the 12 Test-playing nations, ranked on the last 18 months'}
          </p>
        </div>
        <p className="page-subtitle">
          {players.data?.total?.toLocaleString() ?? '—'} players · {isIplSeason ? `IPL ${players.data?.season?.name || ''}` : format === 'International' ? 'T20I + ODI + Test' : format}
        </p>
      </div>

      <PageFormatFilter format={format} onChange={setFormat} />

      {/* Search + Sort */}
      <div className="flex flex-col sm:flex-row gap-3">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-gray-500" />
          <input
            type="text"
            placeholder="Search players..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="form-input pl-10"
          />
        </div>
        <select
          aria-label="Rank players by"
          value={sortBy}
          onChange={(e) => setSortBy(validPlayerSort(e.target.value))}
          className="form-select w-full sm:w-56"
        >
          <option value="impact_score">{impactLabel}</option>
          <option value="batting_average">Batting Average</option>
          <option value="strike_rate">Batting Strike Rate</option>
          <option value="bowling_average">Bowling Average</option>
          <option value="bowling_strike_rate">Bowling Strike Rate</option>
          <option value="economy">Bowling Economy</option>
          <option value="career_runs">{scopeLabel} runs</option>
          <option value="career_wickets">{scopeLabel} wickets</option>
        </select>
      </div>

      <p className="text-[11px] text-gray-400">
        {recentStats
          ? `Statistics cover the same 18-month period${statsWindow ? `: ${statsWindow.start} to ${statsWindow.end}` : ''}, with at least three matches played. Open a profile for career statistics and career impact.`
          : statsContext === 'season' ? `Statistics cover IPL ${players.data?.season?.name || 'the latest season'} only. Player labels show their team in this edition; profiles open career statistics.`
            : 'Search results show career statistics and career impact.'}
      </p>
      {players.data?.qualification?.description && <p className="text-xs text-gray-300" role="note">{players.data.qualification.description}</p>}
      {recentStats && !players.isLoading && !players.isError && <RecentCoverageNotice coverage={players.data?.coverage} />}

      {/* Player Grid */}
      {players.isLoading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {Array.from({ length: 12 }).map((_, i) => (
            <div key={i} className="card-solid p-4 space-y-3">
              <div className="flex items-center gap-3"><Skeleton className="h-10 w-10 shrink-0 rounded-full" /><div className="flex-1 space-y-2"><Skeleton className="h-4 w-3/4" /><Skeleton className="h-3 w-1/2" /></div><Skeleton className="h-9 w-9 shrink-0 rounded-full" /></div>
              <div className="grid grid-cols-3 gap-2 pt-3">{[0, 1, 2].map(column => <div key={column} className="space-y-2"><Skeleton className="h-2.5 w-3/4" /><Skeleton className="h-4 w-1/2" /></div>)}</div>
            </div>
          ))}
        </div>
      ) : players.isError ? (
        <ErrorCard message="Failed to load players" onRetry={() => players.refetch()} />
      ) : filtered.length > 0 ? (
        <PlayerGrid players={filtered} format={format} statsContext={statsContext} impactLabel={impactLabel} sortBy={sortBy} />
      ) : (
        <EmptyState title={players.data?.qualification ? 'No qualified players' : 'No players found'} message={players.data?.qualification ? 'No players meet this leaderboard’s qualification. Try another format or statistic.' : 'Try adjusting your search or format filter.'} />
      )}
    </div>
  )
}

// Keep keystrokes in the search field from rerendering every player portrait
// and statistics card before the debounced query changes.
const PlayerGrid = memo(function PlayerGrid({ players, format, statsContext, impactLabel, sortBy }: {
  players: PlayerRow[]
  format: string
  statsContext: ImpactContext
  impactLabel: string
  sortBy: PlayerSort
}) {
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
      {players.map((player) => (
        <Link
          key={player.id}
          to={playerProfileHref(player.id, format)}
          className="card-solid p-4 hover:bg-white/[0.04] transition-all duration-200 group"
        >
          <div className="flex items-start justify-between mb-2">
            <div className="flex items-center gap-3">
              <PlayerPortrait name={player.name} fullName={player.full_name} imageUrl={player.image_url} size="sm" />
              <div className="min-w-0">
                <p className="text-sm font-medium text-gray-200 truncate group-hover:text-emerald-400 transition-colors">
                  {player.full_name || player.name}
                </p>
                <p className="text-[11px] text-gray-500 truncate">
                  {player.team_name || player.country || '—'}
                </p>
              </div>
            </div>
            {player.impact_score != null && (
              <span title={`${impactLabel}: ${player.impact_score.toFixed(1)} / 100${player.impact_details?.description ? `. ${player.impact_details.description}` : ''}`} aria-label={`${impactLabel}: ${player.impact_score.toFixed(1)} out of 100`} className={`inline-flex shrink-0 flex-col items-center justify-center w-10 h-10 rounded-full text-xs font-bold ${
                player.impact_score >= 70 ? 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30' :
                player.impact_score >= 50 ? 'bg-blue-500/15 text-blue-400 border border-blue-500/30' :
                'bg-amber-500/15 text-amber-400 border border-amber-500/30'
              }`}>
                <strong className="text-xs leading-none">{player.impact_score.toFixed(0)}</strong>
                <span className="mt-1 text-[8px] uppercase leading-none tracking-wide">Impact</span>
              </span>
            )}
          </div>
          <div className="grid grid-cols-3 gap-2 mt-3">
            {playerCardMetrics(player, sortBy, statsContext).map(metric => <div key={metric.key}>
              <p className="text-[10px] text-gray-500 uppercase tracking-wider">{metric.label}</p>
              <p className="text-xs font-semibold text-gray-300 tabular-nums">{displayPlayerMetric(metric)}</p>
            </div>)}
          </div>
        </Link>
      ))}
    </div>
  )
})
