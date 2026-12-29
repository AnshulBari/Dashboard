import { useEffect, useRef } from 'react'
import { Link, useLocation, useNavigate, useOutletContext, useParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import {
  Activity, ArrowLeft, ArrowRight, Award, ChevronDown, CircleDot, Gauge, ShieldCheck,
  Sparkles, Target, TrendingUp, Zap,
} from 'lucide-react'
import { usePlayer } from '@/hooks/useQueries'
import ErrorCard from '@/components/ui/ErrorCard'
import { Skeleton } from '@/components/ui/Skeleton'
import PlayerPortrait from '@/components/ui/PlayerPortrait'
import { queryKeys, type PlayerDetail as PlayerData } from '@/lib/api'
import { groupCareerSources } from '@/lib/careerCoverage'
import { MATCH_FORMATS } from '@/lib/matchFormats'
import { canonicalPlayerLocation, playerDisplayName } from '@/lib/playerNames'
import { identitySplitChoices, type IdentitySplitChoice } from '@/lib/identitySplit'

interface PageContext { format: string; setFormat: (format: string) => void }

function display(value: number | null | undefined, digits = 0) {
  if (value == null) return '—'
  return digits ? value.toFixed(digits) : value.toLocaleString()
}

function displayOvers(balls?: number | null, overs?: number | null) {
  return balls == null ? display(overs, 1) : `${Math.floor(balls / 6).toLocaleString()}.${balls % 6}`
}

function StatTile({ label, value, accent = false }: { label: string; value: string | number; accent?: boolean }) {
  return (
    <div className={`profile-stat ${accent ? 'profile-stat-accent' : ''}`}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  )
}

function bowlingFirst(data?: PlayerData) {
  if (data?.primary_skill) return data.primary_skill === 'bowling'
  const role = `${data?.role || ''} ${data?.role_label || ''}`.toLowerCase().replace(/[-_]/g, ' ')
  return /\bbowler\b|\bbowling all\s*rounder\b/.test(role)
}

function ProfileHero({ data, identity = data, format, setFormat, loading }: {
  data?: PlayerData
  identity?: PlayerData
  format: string
  setFormat: (format: string) => void
  loading: boolean
}) {
  const preferBowling = bowlingFirst(identity)
  const average = preferBowling ? data?.bowling?.bowling_average : data?.batting_average
  const rate = preferBowling ? data?.bowling?.economy : data?.strike_rate
  const summary = preferBowling ? [
    { label: 'Matches', value: data?.bowling?.matches },
    { label: 'Innings', value: data?.bowling?.innings },
    { label: 'Career wickets', value: data?.bowling?.wickets },
    { label: 'Balls bowled', value: data?.bowling?.balls_bowled },
  ] : [
    { label: 'Matches', value: data?.matches },
    { label: 'Innings', value: data?.innings },
    { label: 'Career runs', value: data?.runs },
    { label: 'Highest score', value: data?.highest_score },
  ]
  return (
      <section className="player-profile-hero">
        <div className="profile-hero-grid">
          <div className="profile-identity">
            {identity ? <PlayerPortrait name={identity.name} fullName={identity.full_name} imageUrl={identity.image_url} size="hero" className="profile-avatar" showStatus /> : <Skeleton className="profile-avatar" />}
            <div className="profile-identity-copy min-w-0">
              <p className="panel-kicker flex items-center gap-2"><CircleDot className="h-3 w-3" /> Player intelligence</p>
              {identity ? <h1>{playerDisplayName(identity)}</h1> : loading ? <Skeleton className="mt-3 h-10 w-full max-w-72" /> : <h1>Player profile</h1>}
            </div>
            <div className="profile-tags">
                {identity && <span className="profile-role-tag" title={identity.role_source === 'catalog' ? 'Role based on batting position across catalog matches' : undefined}>{identity.role_label || 'Player'}</span>}
                {data?.team_name && <span className="profile-team-tag">{data.team_name}</span>}
                {data?.country && data.country !== data.team_name && <span>{data.country}</span>}
                {loading && !data && <Skeleton className="h-6 w-12" />}
                <label className="profile-format-control">
                  <strong aria-hidden="true">{format}</strong>
                  <ChevronDown size={11} aria-hidden="true" />
                  <select aria-label="Player statistics format" value={format} onChange={event => setFormat(event.target.value)}>
                    {MATCH_FORMATS.map(option => <option key={option.value} value={option.value}>{option.value}</option>)}
                  </select>
                </label>
            </div>
          </div>

          <div className="profile-ratings">
            <div className="rating-ring rating-ring-primary">
              <strong>{loading ? <span className="skeleton block h-6 w-10" aria-hidden="true" /> : display(data?.impact_score, 1)}</strong>
              <span>Career impact</span>
            </div>
            <div className="rating-ring">
              <strong>{loading ? <span className="skeleton block h-6 w-10" aria-hidden="true" /> : display(average, 1)}</strong>
              <span>{preferBowling ? 'Bowling avg' : 'Average'}</span>
            </div>
            <div className="rating-ring">
              <strong>{loading ? <span className="skeleton block h-6 w-10" aria-hidden="true" /> : display(rate, 1)}</strong>
              <span>{preferBowling ? 'Economy' : 'Strike rate'}</span>
            </div>
          </div>
        </div>

        <div className="profile-hero-stats">
          {summary.map(stat => <div key={stat.label}><span>{stat.label}</span><strong>{loading ? <span className="skeleton block h-6 w-16" aria-hidden="true" /> : display(stat.value)}</strong></div>)}
        </div>
      </section>
  )
}

export default function PlayerDetail() {
  const { id = '' } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { format, setFormat } = useOutletContext<PageContext>()
  const player = usePlayer(id, format)
  const canonicalId = player.data?.canonical_id || player.data?.id
  useEffect(() => {
    const canonical = canonicalPlayerLocation(id, canonicalId, location.search, location.hash)
    if (!canonical) return
    // The alias response already contains the canonical profile. Reuse that
    // verified response so replacing its URL does not flash or fetch twice.
    if (player.data && player.data.id === canonicalId) {
      queryClient.setQueryData(queryKeys.player.detail(canonicalId, format), player.data)
    }
    navigate(canonical, { replace: true })
  }, [id, canonicalId, location.search, location.hash, format, player.data, queryClient, navigate])
  const previousIdentity = useRef<PlayerData>()
  useEffect(() => { if (player.data) previousIdentity.current = player.data }, [player.data])
  const identity = player.data || (previousIdentity.current?.id === id ? previousIdentity.current : undefined)
  const splitChoices = identitySplitChoices(player.data?.identity_review, format, id)

  return (
    <div className="player-profile-content space-y-4">
      <Link to={`/players${format !== 'International' ? `?format=${format}` : ''}`} className="btn-ghost -ml-2 w-fit gap-2">
        <ArrowLeft className="h-3.5 w-3.5" /> Back to players
      </Link>
      <ProfileHero data={player.data} identity={identity} format={format} setFormat={setFormat} loading={player.isLoading} />
      {player.isLoading ? (
        <div className="grid gap-4 lg:grid-cols-2" role="status" aria-label={`Loading ${format} statistics`}>
          <Skeleton className="h-72 rounded-[20px]" />
          <Skeleton className="h-72 rounded-[20px]" />
        </div>
      ) : player.isError || !player.data ? (
        <div className="card-solid">
          <ErrorCard title="Player profile unavailable" message="The player record could not be loaded. Choose another format or try again." onRetry={() => player.refetch()} />
        </div>
      ) : splitChoices.length >= 2 ? (
        <IdentitySplitChooser choices={splitChoices} message={player.data.identity_review?.message} />
      ) : <PlayerStatistics data={player.data} activeFormat={format} />}
    </div>
  )
}

function IdentitySplitChooser({ choices, message }: { choices: IdentitySplitChoice[]; message?: string }) {
  return (
    <section className="card-solid overflow-hidden" aria-labelledby="identity-choice-heading">
      <div className="panel-header">
        <div>
          <p className="panel-kicker">Player identity</p>
          <h2 id="identity-choice-heading" className="mt-1 font-display text-base font-semibold text-white">Choose a player</h2>
        </div>
      </div>
      <p className="px-5 pt-4 text-sm leading-relaxed text-gray-300">
        {message || 'This name belongs to more than one player. Select the profile you want to view.'}
      </p>
      <div className="grid gap-3 p-4 sm:grid-cols-2">
        {choices.map(choice => (
          <Link key={choice.id} to={choice.href} className="group flex min-h-[96px] items-center gap-3 rounded-xl border border-white/10 bg-white/[.02] px-4 py-3 transition-colors hover:border-brand-400/50 hover:bg-white/[.04] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-300 motion-reduce:transition-none">
            <PlayerPortrait name={choice.name} size="sm" />
            <span className="min-w-0 flex-1">
              <strong className="block text-sm text-white">{choice.name}</strong>
              {choice.country && <span className="mt-1 block text-xs text-gray-300">{choice.country}</span>}
              <span className="mt-1 block text-xs text-gray-400">{choice.formats.map(value => value === 'T20' ? 'IPL' : value).join(' · ')}</span>
            </span>
            <ArrowRight className="h-4 w-4 shrink-0 text-brand-300" aria-hidden="true" />
          </Link>
        ))}
      </div>
    </section>
  )
}

function DisciplineStatistics({ data, discipline, format }: { data: PlayerData; discipline: 'batting' | 'bowling'; format: string }) {
  const batting = discipline === 'batting'
  const available = batting
    ? data.matches != null || data.runs != null || data.innings != null
    : Boolean(data.bowling && (data.bowling.matches != null || data.bowling.wickets != null || data.bowling.overs != null))
  const percent = (value?: number | null) => value == null ? display(value) : `${value.toFixed(1)}%`
  const stats = batting ? [
    { label: 'Runs', value: display(data.runs) },
    { label: 'Average', value: display(data.batting_average, 2) },
    { label: 'Strike rate', value: display(data.strike_rate, 2) },
    { label: 'Balls faced', value: display(data.balls_faced) },
    { label: 'Not outs', value: display(data.not_outs) },
    { label: 'Fours', value: display(data.fours) },
    { label: 'Sixes', value: display(data.sixes) },
    { label: 'Fifties', value: display(data.fifties) },
    { label: 'Hundreds', value: display(data.hundreds) },
    { label: 'Boundary share', value: percent(data.boundary_pct) },
    ...(data.dot_ball_pct != null ? [{ label: 'Dot-ball share', value: percent(data.dot_ball_pct) }] : []),
    { label: 'Best score', value: display(data.highest_score) },
  ] : [
    { label: 'Wickets', value: display(data.bowling?.wickets) },
    { label: 'Overs', value: displayOvers(data.bowling?.balls_bowled, data.bowling?.overs) },
    { label: 'Average', value: display(data.bowling?.bowling_average, 2) },
    { label: 'Economy', value: display(data.bowling?.economy, 2) },
    { label: 'Strike rate', value: display(data.bowling?.strike_rate, 2) },
    ...(data.bowling?.dot_ball_pct != null ? [{ label: 'Dot-ball share', value: percent(data.bowling.dot_ball_pct) }] : []),
  ]

  return (
    <section className="card-solid overflow-hidden" data-profile-discipline={discipline}>
      <div className="panel-header">
        <div>
          <p className="panel-kicker">{batting ? 'Career output' : 'With the ball'}</p>
          <h2 className="mt-1 font-display text-sm font-semibold text-white">{batting ? 'Batting intelligence' : 'Bowling intelligence'}</h2>
        </div>
        {batting ? <TrendingUp className="h-4 w-4 text-brand-400" /> : <Award className="h-4 w-4 text-brand-400" />}
      </div>
      {available ? (
        <div className={`profile-stat-grid${batting ? '' : ' profile-bowling-stat-grid'}`}>
          {stats.map((stat, index) => <StatTile key={stat.label} label={stat.label} value={stat.value} accent={index === 0} />)}
        </div>
      ) : <div className="profile-no-data">No {discipline} summary is available for {format}.</div>}
    </section>
  )
}

function PlayerStatistics({ data, activeFormat }: { data: PlayerData; activeFormat: string }) {
  const preferBowling = bowlingFirst(data)
  const hasBowling = Boolean(data.bowling && (
    data.bowling.matches != null || data.bowling.wickets != null || data.bowling.overs != null
  ))
  const sources = groupCareerSources(data.career_coverage?.sources)
  const unverifiedFormats = data.career_coverage?.unverified_formats?.map(value => value === 'T20' ? 'IPL' : value)
  const hasPhases = [data.powerplay_runs, data.middle_runs, data.death_runs].some(value => value != null)

  return (
    <>
      <div className="profile-coverage-note text-xs text-gray-400">
        {data.identity_review && <p className="mb-2 text-amber-200">This catalog entry combines uncertain player identities. Career totals are withheld while its match records are separated.</p>}
        {data.classification_review && data.scope_note && (
          <div className="mb-3 space-y-1 text-amber-100" role="note" aria-label="Excluded non-international fixtures">
            <p>{data.scope_note}</p>
            {data.classification_review.matches.length > 0 && <p>Excluded fixtures: {data.classification_review.matches.map((match, index) => <span key={match.id}>{index > 0 && ' · '}<Link to={`/matches/${match.id}`} className="text-brand-300 underline underline-offset-2">{match.team_a && match.team_b ? `${match.team_a} v ${match.team_b}` : `Fixture ${index + 1}`}{match.match_date ? ` (${match.match_date})` : ''}</Link></span>)}</p>}
            <p><Link to="/coverage" className="text-brand-300 underline underline-offset-2">Data coverage</Link>{data.classification_review.source_urls.map((url, index) => <span key={url}> · <a href={url} target="_blank" rel="noopener noreferrer" className="text-brand-300 underline underline-offset-2">Classification source{data.classification_review!.source_urls.length > 1 ? ` ${index + 1}` : ''}</a></span>)}</p>
          </div>
        )}
        {data.impact_details?.eligibility_status === 'missing_primary_inputs' && <p className="mb-2 text-amber-200">Career Impact is not rated: published inputs for this player's primary discipline are incomplete. Available components do not represent the whole career.</p>}
        {data.career_coverage?.complete ? <p>Verified full-career totals across all years and opponents{activeFormat === 'T20' ? ' within IPL' : ''}. Match-by-match and tournament views have separate catalog coverage. Unreported metrics are shown as —.</p>
          : data.classification_review?.withheld_formats?.length ? <p>Unavailable official career totals are shown as —. Any totals shown cover the available verified formats; excluded fixtures remain readable in their scorecards.</p>
          : <p>These totals include partial catalog records{unverifiedFormats?.length ? ` for ${unverifiedFormats.join(', ')}` : ''} while full-career records are verified. <Link to="/coverage" className="text-brand-400 underline">Check data coverage</Link></p>}
        {sources.length > 0 && <p className="mt-1">Career sources: {sources.map((source, index) => <span key={source.url}>{index > 0 && ' · '}<a className="text-brand-300 underline" href={source.url} target="_blank" rel="noopener noreferrer">{source.name}</a>{` (${source.formats.join(', ')}`}{source.checkedAt && `; checked ${new Date(source.checkedAt).toLocaleDateString()}`}{')'}</span>)}</p>}
      </div>
      <div className="profile-layout">
        <div className="space-y-4 lg:col-span-2">
          <DisciplineStatistics data={data} discipline={preferBowling ? 'bowling' : 'batting'} format={activeFormat} />
          {(preferBowling || hasBowling) && <DisciplineStatistics data={data} discipline={preferBowling ? 'batting' : 'bowling'} format={activeFormat} />}

          {hasPhases && <section className="card-solid overflow-hidden">
            <div className="panel-header">
              <div>
                <p className="panel-kicker">Tactical split</p>
                <h2 className="mt-1 font-display text-sm font-semibold text-white">Performance by innings phase</h2>
              </div>
              <Target className="h-4 w-4 text-brand-400" />
            </div>
            <div className="phase-grid">
              {[
                { name: 'Powerplay', runs: data.powerplay_runs, rate: data.powerplay_strike_rate, icon: Zap },
                { name: 'Middle overs', runs: data.middle_runs, rate: data.middle_strike_rate, icon: Activity },
                { name: 'Death overs', runs: data.death_runs, rate: data.death_strike_rate, icon: Gauge },
              ].map((phase) => (
                <div className="phase-card" key={phase.name}>
                  <span className="phase-icon"><phase.icon /></span>
                  <div>
                    <h3>{phase.name}</h3>
                    <p><strong>{display(phase.runs)}</strong> runs</p>
                    <p><strong>{display(phase.rate, 1)}</strong> strike rate</p>
                  </div>
                </div>
              ))}
            </div>
          </section>}
        </div>

        <aside className="space-y-4">
          <section className="card-solid overflow-hidden">
            <div className="panel-header">
              <div>
                <p className="panel-kicker">Player profile</p>
                <h2 className="mt-1 font-display text-sm font-semibold text-white">Technique</h2>
              </div>
              <ShieldCheck className="h-4 w-4 text-brand-400" />
            </div>
            <dl className="profile-facts">
              <div><dt>Batting style</dt><dd>{data.batting_style || 'Not available'}</dd></div>
              <div><dt>Bowling style</dt><dd>{data.bowling_style || 'Not available'}</dd></div>
              <div><dt>Role</dt><dd title={data.role_source === 'catalog' ? 'Based on batting position across catalog matches' : undefined}>{data.role_label || 'Player'}</dd></div>
              <div><dt>Current team</dt><dd>{data.team_name || 'Not recorded'}</dd></div>
              <div><dt>Data format</dt><dd className="text-brand-300">{activeFormat}</dd></div>
              {data.career_spans?.filter(span => span.first_match_date && span.last_match_date).map(span => (
                <div key={span.format}><dt>{span.format === 'T20' ? 'IPL' : span.format} career</dt><dd>{span.first_match_date!.slice(0, 4)}–{span.last_match_date!.slice(0, 4)}</dd></div>
              ))}
            </dl>
            {data.profile_source_url && (
              <p className="border-t border-white/[.07] px-5 py-3 text-[10px] text-gray-400">
                Technique details from{' '}
                <a href={data.profile_source_url} target="_blank" rel="noopener noreferrer" className="text-brand-300 underline underline-offset-2">published profile</a>
              </p>
            )}
          </section>

          <section className="profile-insight">
            <Sparkles />
            <div>
              <span>Career impact</span>
              <strong>{data.impact_score == null ? 'Not rated' : `${display(data.impact_score, 1)} / 100`}</strong>
              <p>{data.impact_details?.description || 'Career performance quality (80%) and cumulative runs or wickets (20%), adjusted for evidence. The stronger skill leads, with a bonus for a substantive second skill. Recent form is excluded.'}</p>
              {data.impact_details?.provisional && <p className="mt-2 text-xs text-amber-200">Provisional estimate: limited career evidence; this is not an established career rating.</p>}
              {Array.isArray(data.impact_details?.unrated_disciplines) && data.impact_details.unrated_disciplines.length > 0 && <p className="mt-2 text-xs text-amber-200">Some published career inputs are unavailable. This rating covers only the disciplines and formats with enough data; it may understate overall career impact.</p>}
              <details className="profile-impact-methodology mt-3 text-xs">
                <summary className="cursor-pointer py-2 font-semibold text-brand-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand-300">How Career Impact works</summary>
                <p className="mt-2">Batting uses average, runs per innings and scoring rate. Bowling uses average, strike rate and economy. Both skills earn independent credit; a weaker skill never reduces the primary score.</p>
                {data.impact_details?.model_version === 'career-impact-v4' && <p className="mt-2">Allrounder recognition depends on both skills’ quality, contribution and evidence. Confidence grows smoothly rather than jumping at an innings threshold.</p>}
                <p className="mt-2">An established 80–89 indicates sustained elite contribution; 90+ is exceptional. Provisional scores remain estimates. These are Crease ratings with no era, opposition, pressure or unrecorded fielding adjustment.</p>
                {Boolean(data.impact_details?.formats?.length) && (
                  <div className="mt-3 space-y-2" aria-label="Career impact by format">
                    {data.impact_details?.formats?.map(part => (
                      <div key={part.format} className="flex items-center justify-between gap-3 border-t border-white/10 pt-2">
                        <span>{part.format}{data.impact_details?.eligibility_status === 'missing_primary_inputs' && part.batting_score == null && part.bowling_score != null ? ' · bowling component' : ''}{part.provisional ? ' · provisional' : ''} <span className="text-gray-400">({Math.round(part.weight * 100)}%)</span></span>
                        <strong className="!text-sm tabular-nums">{display(part.score, 1)}</strong>
                      </div>
                    ))}
                  </div>
                )}
              </details>
            </div>
          </section>
        </aside>
      </div>
    </>
  )
}
