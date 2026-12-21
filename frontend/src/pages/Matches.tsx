import { Link, useOutletContext } from 'react-router-dom'
import { useLiveMatches, useMatchList } from '@/hooks/useQueries'
import { SkeletonMatch } from '@/components/ui/Skeleton'
import ErrorCard from '@/components/ui/ErrorCard'
import EmptyState from '@/components/ui/EmptyState'
import FormatBadge from '@/components/ui/FormatBadge'
import CountryFlag from '@/components/ui/CountryFlag'
import CricketPulseWidget from '@/components/CricketPulseWidget'
import PageHeader from '@/components/PageHeader'
import { USE_CRICKET_PULSE } from '@/lib/liveScores'
import type { LiveMatch, MatchRow } from '@/lib/api'

interface PageContext { format: string }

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

function matchesFormat(match: LiveMatch, format: string) {
  if (format === 'International') return true
  const liveFormat = (match.format || '').trim().toLowerCase()
  const requested = format.trim().toLowerCase()
  if (requested === 't20i') return liveFormat === 't20i' || liveFormat === 't20'
  return liveFormat === requested
}

function isLive(match: LiveMatch) {
  return ['live', 'in progress', 'ongoing'].includes((match.status || '').trim().toLowerCase())
}

function HistoricalMatchCard({ match }: { match: MatchRow }) {
  return (
    <Link
      to={`/matches/${match.id}`}
      className="card-solid historical-match-card block p-4 transition-colors duration-200 group hover:bg-white/[0.04]"
      aria-label={`${match.team_a || 'Team'} versus ${match.team_b || 'Team'}, ${match.match_date || 'completed match'} scorecard`}
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <span className="text-xs text-gray-400">{match.match_date || 'Date unavailable'}</span>
        <FormatBadge format={match.format} />
      </div>
      <div className="historical-match-teams space-y-2">
        <div className="flex items-start justify-between gap-4">
          <span className="flex min-w-0 items-center gap-2"><CountryFlag team={match.team_a} size="sm" /><span className="text-sm font-semibold text-gray-100">{match.team_a || 'TBD'}</span></span>
          <strong className="shrink-0 text-sm font-semibold tabular-nums text-gray-100">{match.score_team_a || '—'}</strong>
        </div>
        <div className="flex items-start justify-between gap-4">
          <span className="flex min-w-0 items-center gap-2"><CountryFlag team={match.team_b} size="sm" /><span className="text-sm font-semibold text-gray-100">{match.team_b || 'TBD'}</span></span>
          <strong className="shrink-0 text-sm font-semibold tabular-nums text-gray-100">{match.score_team_b || '—'}</strong>
        </div>
      </div>
      <div className="historical-match-meta mt-3 space-y-1 text-xs text-gray-400">
        {match.competition_name && <p>{match.competition_name}</p>}
        {match.venue && <p>{match.venue}</p>}
      </div>
      <p className="historical-match-result mt-3 border-t border-white/10 pt-3 text-xs font-medium text-brand-300">{match.result || 'Result unavailable'}</p>
    </Link>
  )
}

function LiveMatchCard({ match }: { match: LiveMatch }) {
  return (
    <article className="match-card match-card-live p-4">
      <div className="mb-3 flex items-center justify-between gap-3">
        <span className="live-badge"><span className="live-dot" />Live</span>
        <FormatBadge format={match.format || 'Match'} />
      </div>
      <p className="mb-3 text-xs text-gray-400">
        {match.competition || match.venue || 'International cricket'}
      </p>
      <div className="space-y-3">
        <div className="flex items-center justify-between gap-4">
          <span className="flex min-w-0 items-center gap-2">
            <CountryFlag team={match.team_a} size="sm" />
            <span className="text-sm font-semibold text-gray-100">{match.team_a || 'TBA'}</span>
          </span>
          <strong className="shrink-0 font-mono text-xs text-emerald-400">{match.score_team_a || '—'}</strong>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="flex min-w-0 items-center gap-2">
            <CountryFlag team={match.team_b} size="sm" />
            <span className="text-sm font-semibold text-gray-100">{match.team_b || 'TBA'}</span>
          </span>
          <strong className="shrink-0 font-mono text-xs text-emerald-400">{match.score_team_b || '—'}</strong>
        </div>
      </div>
      <p className="mt-4 border-t border-white/[.06] pt-3 text-xs text-gray-400">
        {match.result || match.venue || 'Match update pending'}
      </p>
    </article>
  )
}

export default function Matches() {
  const { format } = useOutletContext<PageContext>()
  const matches = useMatchList({
    format,
    limit: 50,
    full_members_only: true,
    recent_only: true,
    completed_only: true,
  })
  const live = useLiveMatches(!USE_CRICKET_PULSE)
  const showWidget = USE_CRICKET_PULSE || live.isError || live.data?.stale
    || (!live.isLoading && !live.data?.provider_available)
  const liveMatches = (live.data?.data || [])
    .filter(isFullMemberMatch)
    .filter((match) => matchesFormat(match, format))
    .filter(isLive)
  const recentMatches = matches.data?.matches || []
  const hasLivePanel = showWidget || live.isLoading || liveMatches.length > 0

  return (
    <div className="space-y-6">
      <PageHeader title="Matches" filterLabel="Results format"
        subtitle={showWidget
          ? 'Completed Full Member internationals with innings scorecards. The results filter does not change the external all-match live feed.'
          : 'Live and recently concluded Full Member internationals with innings scorecards.'}
        controls={<p className="text-sm text-gray-400">{matches.data?.total?.toLocaleString() ?? '—'} recent results</p>} />

      <div className={`matches-layout${hasLivePanel ? ' matches-with-live' : ''}`}>
      {hasLivePanel && (
        <section className="matches-live-column space-y-3">
          <div className="section-header">
            <div>
              <h2 className="mt-1 section-title flex items-center gap-2">
                {showWidget ? 'Live scores and fixtures' : 'Live Full Member matches'} {liveMatches.length > 0 && <span className="live-dot" />}
              </h2>
            </div>
          </div>
          {showWidget ? (
            <div className="card-solid live-feed-panel p-4 sm:p-5"><CricketPulseWidget compact /></div>
          ) : live.isLoading ? (
            <div className="space-y-3">
              {Array.from({ length: 3 }).map((_, index) => <SkeletonMatch key={index} />)}
            </div>
          ) : (
            <div className="space-y-3">
              {liveMatches.map((match) => <LiveMatchCard key={match.match_id} match={match} />)}
            </div>
          )}
        </section>
      )}

      <section className="matches-results-column space-y-3">
        <div className="section-header">
          <div>
            <h2 className="mt-1 section-title">Recently concluded matches</h2>
          </div>
          <span className="text-xs text-gray-400">12 Test-playing nations</span>
        </div>

        {matches.isLoading ? (
          <div className="space-y-3">
            {Array.from({ length: 10 }).map((_, index) => <SkeletonMatch key={index} />)}
          </div>
        ) : matches.isError ? (
          <ErrorCard message="Failed to load recent Full Member matches" onRetry={() => matches.refetch()} />
        ) : recentMatches.length > 0 ? (
          <div className="space-y-2">
            {recentMatches.map((match) => <HistoricalMatchCard key={match.id} match={match} />)}
          </div>
        ) : (
          <EmptyState title="No recent matches found" message="No Full Member results are available for this format." />
        )}
      </section>
      </div>
    </div>
  )
}
