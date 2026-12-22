import { Link, useOutletContext, useParams } from 'react-router-dom'
import {
  Activity, ArrowLeft, Award, ChevronDown, CircleDot, Gauge, ShieldCheck,
  Sparkles, Target, TrendingUp, Zap,
} from 'lucide-react'
import { usePlayer } from '@/hooks/useQueries'
import ErrorCard from '@/components/ui/ErrorCard'
import { Skeleton } from '@/components/ui/Skeleton'
import PlayerPortrait from '@/components/ui/PlayerPortrait'
import type { PlayerDetail as PlayerData } from '@/lib/api'
import { MATCH_FORMATS } from '@/lib/matchFormats'

interface PageContext { format: string; setFormat: (format: string) => void }

function display(value: number | null | undefined, digits = 0) {
  if (value == null) return '—'
  return digits ? value.toFixed(digits) : value.toLocaleString()
}

function StatTile({ label, value, accent = false }: { label: string; value: string | number; accent?: boolean }) {
  return (
    <div className={`profile-stat ${accent ? 'profile-stat-accent' : ''}`}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  )
}

function ProfileHero({ data, format, setFormat, loading }: {
  data?: PlayerData
  format: string
  setFormat: (format: string) => void
  loading: boolean
}) {
  return (
      <section className="player-profile-hero">
        <div className="profile-hero-grid">
          <div className="profile-identity">
            {data ? <PlayerPortrait name={data.name} fullName={data.full_name} imageUrl={data.image_url} size="hero" className="profile-avatar" showStatus /> : <Skeleton className="profile-avatar" />}
            <div className="min-w-0 flex-1">
              <p className="panel-kicker flex items-center gap-2"><CircleDot className="h-3 w-3" /> Player intelligence</p>
              {data ? <h1>{data.full_name || data.name}</h1> : loading ? <Skeleton className="mt-3 h-10 w-full max-w-72" /> : <h1>Player profile</h1>}
              {data?.full_name && data.full_name !== data.name && <p className="profile-known-as">Known as {data.name}</p>}
              <div className="profile-tags">
                {data && <span>{data.role_label || 'Player'}</span>}
                {data?.team_name && <span>{data.team_name}</span>}
                {data?.country && <span>{data.country}</span>}
                <label className="profile-format-control">
                  <strong aria-hidden="true">{format}</strong>
                  <ChevronDown size={14} aria-hidden="true" />
                  <select aria-label="Player statistics format" value={format} onChange={event => setFormat(event.target.value)}>
                    {MATCH_FORMATS.map(option => <option key={option.value} value={option.value}>{option.value}</option>)}
                  </select>
                </label>
              </div>
            </div>
          </div>

          <div className="profile-ratings">
            <div className="rating-ring rating-ring-primary">
              <strong>{loading ? <span className="skeleton block h-6 w-10" aria-hidden="true" /> : display(data?.impact_score, 1)}</strong>
              <span>Career impact</span>
            </div>
            <div className="rating-ring">
              <strong>{loading ? <span className="skeleton block h-6 w-10" aria-hidden="true" /> : display(data?.batting_average, 1)}</strong>
              <span>Average</span>
            </div>
            <div className="rating-ring">
              <strong>{loading ? <span className="skeleton block h-6 w-10" aria-hidden="true" /> : display(data?.strike_rate, 1)}</strong>
              <span>Strike rate</span>
            </div>
          </div>
        </div>

        <div className="profile-hero-stats">
          {[
            { label: 'Matches', value: data?.matches },
            { label: 'Innings', value: data?.innings },
            { label: 'Career runs', value: data?.runs },
            { label: 'Highest score', value: data?.highest_score },
          ].map(stat => <div key={stat.label}><span>{stat.label}</span><strong>{loading ? <span className="skeleton block h-6 w-16" aria-hidden="true" /> : display(stat.value)}</strong></div>)}
        </div>
      </section>
  )
}

export default function PlayerDetail() {
  const { id = '' } = useParams()
  const { format, setFormat } = useOutletContext<PageContext>()
  const player = usePlayer(id, format)

  return (
    <div className="space-y-4">
      <Link to={`/players${format !== 'International' ? `?format=${format}` : ''}`} className="btn-ghost -ml-2 w-fit gap-2">
        <ArrowLeft className="h-3.5 w-3.5" /> Back to players
      </Link>
      <ProfileHero data={player.data} format={format} setFormat={setFormat} loading={player.isLoading} />
      {player.isLoading ? (
        <div className="grid gap-4 lg:grid-cols-2" role="status" aria-label={`Loading ${format} statistics`}>
          <Skeleton className="h-72 rounded-[20px]" />
          <Skeleton className="h-72 rounded-[20px]" />
        </div>
      ) : player.isError || !player.data ? (
        <div className="card-solid">
          <ErrorCard title="Player profile unavailable" message="The player record could not be loaded. Choose another format or try again." onRetry={() => player.refetch()} />
        </div>
      ) : <PlayerStatistics data={player.data} activeFormat={format} />}
    </div>
  )
}

function PlayerStatistics({ data, activeFormat }: { data: PlayerData; activeFormat: string }) {
  const hasBatting = data.matches != null || data.runs != null || data.innings != null
  const hasBowling = Boolean(data.bowling && (
    data.bowling.matches != null || data.bowling.wickets != null || data.bowling.overs != null
  ))

  return (
    <>
      <p className="text-xs text-gray-400">These totals reflect available catalog matches and may not represent a complete career. <Link to="/coverage" className="text-brand-400 underline">Check data coverage</Link></p>
      <div className="profile-layout">
        <div className="space-y-4 lg:col-span-2">
          <section className="card-solid overflow-hidden">
            <div className="panel-header">
              <div>
                <p className="panel-kicker">Career output</p>
                <h2 className="mt-1 font-display text-sm font-semibold text-white">Batting intelligence</h2>
              </div>
              <TrendingUp className="h-4 w-4 text-brand-400" />
            </div>
            {hasBatting ? (
              <div className="profile-stat-grid">
                <StatTile label="Runs" value={display(data.runs)} accent />
                <StatTile label="Average" value={display(data.batting_average, 2)} />
                <StatTile label="Strike rate" value={display(data.strike_rate, 2)} />
                <StatTile label="Balls faced" value={display(data.balls_faced)} />
                <StatTile label="Not outs" value={display(data.not_outs)} />
                <StatTile label="Fours" value={display(data.fours)} />
                <StatTile label="Sixes" value={display(data.sixes)} />
                <StatTile label="Fifties" value={display(data.fifties)} />
                <StatTile label="Hundreds" value={display(data.hundreds)} />
                <StatTile label="Boundary share" value={data.boundary_pct == null ? '—' : `${data.boundary_pct.toFixed(1)}%`} />
                <StatTile label="Dot-ball share" value={data.dot_ball_pct == null ? '—' : `${data.dot_ball_pct.toFixed(1)}%`} />
                <StatTile label="Best score" value={display(data.highest_score)} />
              </div>
            ) : (
              <div className="profile-no-data">No batting summary is available for {activeFormat}.</div>
            )}
          </section>

          <section className="card-solid overflow-hidden">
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
          </section>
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
              <div><dt>Role</dt><dd>{data.role_label || 'Player'}</dd></div>
              <div><dt>Current team</dt><dd>{data.team_name || 'Not recorded'}</dd></div>
              <div><dt>Data format</dt><dd className="text-brand-300">{activeFormat}</dd></div>
            </dl>
            {data.profile_source_url && (
              <p className="border-t border-white/[.07] px-5 py-3 text-[10px] text-gray-400">
                Player details from{' '}
                <a href={data.profile_source_url} target="_blank" rel="noopener noreferrer" className="text-brand-300 underline underline-offset-2">ICC</a>
              </p>
            )}
          </section>

          {hasBowling && data.bowling && (
            <section className="card-solid overflow-hidden">
              <div className="panel-header">
                <div>
                  <p className="panel-kicker">With the ball</p>
                  <h2 className="mt-1 font-display text-sm font-semibold text-white">Bowling intelligence</h2>
                </div>
                <Award className="h-4 w-4 text-brand-400" />
              </div>
              <div className="bowling-grid">
                <StatTile label="Wickets" value={display(data.bowling.wickets)} accent />
                <StatTile label="Overs" value={display(data.bowling.overs, 1)} />
                <StatTile label="Average" value={display(data.bowling.bowling_average, 2)} />
                <StatTile label="Economy" value={display(data.bowling.economy, 2)} />
                <StatTile label="Strike rate" value={display(data.bowling.strike_rate, 2)} />
                <StatTile label="Dot-ball share" value={data.bowling.dot_ball_pct == null ? '—' : `${data.bowling.dot_ball_pct.toFixed(1)}%`} />
              </div>
            </section>
          )}

          <section className="profile-insight">
            <Sparkles />
            <div>
              <span>Career impact</span>
              <strong>{display(data.impact_score, 1)} / 100</strong>
              <p>{data.impact_details?.description || 'Format-relative batting and bowling output and efficiency, adjusted for sample size. Career performance carries 85% of the score and recent performance 15% when available.'}</p>
            </div>
          </section>
        </aside>
      </div>
    </>
  )
}
