import { Radio } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useLiveMatches } from '@/hooks/useQueries'
import { SkeletonMatch } from '@/components/ui/Skeleton'
import EmptyState from '@/components/ui/EmptyState'
import FormatBadge from '@/components/ui/FormatBadge'
import CountryFlag from '@/components/ui/CountryFlag'
import CricketPulseWidget from '@/components/CricketPulseWidget'
import PageHeader from '@/components/PageHeader'
import { USE_CRICKET_PULSE } from '@/lib/liveScores'
import type { LiveMatch } from '@/lib/api'

const FULL_MEMBER_TEAMS = new Set([
  'afghanistan', 'australia', 'bangladesh', 'england', 'india', 'ireland',
  'new zealand', 'pakistan', 'south africa', 'sri lanka', 'west indies', 'zimbabwe',
])

function fullMemberName(team: string | null) {
  return (team || '').trim().toLowerCase().replace(/\s+men$/i, '')
}

function isFullMemberMatch(match: LiveMatch) {
  return FULL_MEMBER_TEAMS.has(fullMemberName(match.team_a))
    && FULL_MEMBER_TEAMS.has(fullMemberName(match.team_b))
}

function fixtureTime(value: string | null) {
  if (!value) return 'Start time to be confirmed'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return new Intl.DateTimeFormat(undefined, {
    weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
  }).format(parsed)
}

function statusLabel(status: string | null) {
  const normalized = status?.toLowerCase()
  if (normalized === 'live') return 'LIVE'
  if (normalized === 'upcoming' || normalized === 'scheduled') return 'UPCOMING'
  return 'FINAL'
}

function LiveMatchCard({ match }: { match: LiveMatch }) {
  const isLive = match.status?.toLowerCase() === 'live'
  return (
    <article className={`match-card p-5 ${isLive ? 'match-card-live' : ''}`}>
      <div className="mb-3 flex items-center justify-between gap-3">
        <FormatBadge format={match.format || 'Match'} />
        <span className={isLive ? 'live-badge' : 'badge'}>
          {isLive && <span className="live-dot" />}{statusLabel(match.status)}
        </span>
      </div>
      <p className="mb-3 text-xs text-gray-400">
        {match.competition || match.venue || 'International cricket'}
      </p>
      <div className="space-y-3">
        <div className="flex items-center justify-between gap-4">
          <span className="flex min-w-0 items-center gap-2"><CountryFlag team={match.team_a} size="sm" /><span className="text-sm font-semibold text-gray-100">{match.team_a || 'TBA'}</span></span>
          {isLive && <p className="shrink-0 font-mono text-xs font-bold text-emerald-400">{match.score_team_a || '—'}</p>}
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="flex min-w-0 items-center gap-2"><CountryFlag team={match.team_b} size="sm" /><span className="text-sm font-semibold text-gray-100">{match.team_b || 'TBA'}</span></span>
          {isLive && <p className="shrink-0 font-mono text-xs font-bold text-emerald-400">{match.score_team_b || '—'}</p>}
        </div>
      </div>
      <p className="mt-4 border-t border-white/[.06] pt-3 text-xs text-gray-400">
        {isLive
          ? (match.result || match.venue || 'Match update pending')
          : `${fixtureTime(match.start_time)}${match.venue ? ` · ${match.venue}` : ''}`}
      </p>
    </article>
  )
}

export default function Live() {
  const live = useLiveMatches(!USE_CRICKET_PULSE)
  const providerMatches = (live.data?.data || []).filter(isFullMemberMatch)
  const liveMatches = providerMatches.filter((match) => match.status?.toLowerCase() === 'live')
  const upcomingMatches = providerMatches
    .filter((match) => ['upcoming', 'scheduled'].includes(match.status?.toLowerCase() || ''))
    .sort((a, b) => (a.start_time || '').localeCompare(b.start_time || ''))
  const displayedMatches = liveMatches.length ? liveMatches : upcomingMatches
  const liveAvailable = live.data?.provider_available ?? false
  const showWidget = USE_CRICKET_PULSE || live.isError || live.data?.stale || (!live.isLoading && !liveAvailable)

  return (
    <div className="space-y-6">
      <PageHeader title="Live center" filter={false} subtitle={showWidget
        ? 'Live scores and fixtures across the provider’s available competitions.'
        : 'Live Full Member scores, followed by the next scheduled international fixtures.'} />

      {/* Status banner */}
      {!showWidget && !live.isLoading && (
        <div className="card-solid p-4 flex items-center gap-3 border-emerald-500/20">
            <span className={liveMatches.length ? 'live-badge' : 'badge'}>{liveMatches.length > 0 && <span className="live-dot" />}{liveMatches.length ? 'Live' : 'Upcoming'}</span>
            <span className="text-sm text-gray-300">
              {live.data?.stale ? 'Showing the last available scores' : 'Scores update automatically'}
              {live.data?.fetched_at && ` · Updated ${new Date(live.data.fetched_at).toLocaleTimeString()}`}
            </span>
        </div>
      )}

      {/* Live matches */}
      {showWidget ? (
        <div className="live-feed-layout">
          <section className="card-solid live-feed-panel p-4 sm:p-5" aria-label="Live cricket scores and fixtures">
            <CricketPulseWidget />
          </section>
          <aside className="card-solid live-feed-context p-5 space-y-4">
            <h2 className="section-title">In play and up next</h2>
            <p className="text-sm text-gray-400">The live feed includes the provider’s available international and domestic competitions. When play stops, it may show upcoming fixtures and recent results.</p>
            <p className="text-sm text-gray-400">Crease checks the feed every 65 seconds while you’re viewing it. The provider controls when individual scores update.</p>
            <p className="text-sm text-gray-400">For innings, batting and bowling breakdowns from the historical catalog, open a completed match.</p>
            <Link className="btn-primary inline-flex" to="/matches">Explore match scorecards</Link>
          </aside>
        </div>
      ) : live.isLoading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {Array.from({ length: 3 }).map((_, i) => <SkeletonMatch key={i} />)}
        </div>
      ) : displayedMatches.length > 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {displayedMatches.map((match) => <LiveMatchCard key={match.match_id} match={match} />)}
        </div>
      ) : (
        <EmptyState
          icon={<Radio className="h-10 w-10 text-gray-600" />}
          title="No live or upcoming matches"
          message="No Full Member fixtures are currently listed."
        />
      )}

      {/* Data source footer */}
      {!showWidget && <div className="card-solid p-4">
        <p className="text-xs text-gray-400">
          Live scores and fixture schedule: CricketData.org
        </p>
      </div>}
    </div>
  )
}
