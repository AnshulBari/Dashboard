import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, CalendarDays, MapPin, Trophy } from 'lucide-react'
import { useMatch, useMatchScorecard } from '@/hooks/useQueries'
import ErrorCard from '@/components/ui/ErrorCard'
import EmptyState from '@/components/ui/EmptyState'
import FormatBadge from '@/components/ui/FormatBadge'
import CountryFlag from '@/components/ui/CountryFlag'
import PlayerPortrait from '@/components/ui/PlayerPortrait'
import { Skeleton } from '@/components/ui/Skeleton'
import { externalLinkProps } from '@/lib/safeUrls'

export default function MatchDetail() {
  const { id = '' } = useParams()
  const match = useMatch(id)
  const scorecard = useMatchScorecard(id)
  const [activeInnings, setActiveInnings] = useState(0)
  const detail = match.data
  const innings = scorecard.data?.innings || []
  const selected = innings[Math.min(activeInnings, Math.max(innings.length - 1, 0))]

  if (match.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-6 w-36" />
        <Skeleton className="h-72 w-full rounded-[24px]" />
        <Skeleton className="h-96 w-full rounded-[20px]" />
      </div>
    )
  }

  if (match.isError || !detail) {
    return <ErrorCard title="Match unavailable" message="This match record could not be loaded." onRetry={() => match.refetch()} />
  }

  return (
    <div className="space-y-4">
      <Link to="/matches" className="btn-ghost -ml-2 w-fit gap-2">
        <ArrowLeft className="h-3.5 w-3.5" /> Back to matches
      </Link>

      <section className="match-hero">
        <div className="match-hero-top">
          {detail.classification_review?.scope === 'unofficial_t20'
            ? <span className="rounded border border-amber-300/30 px-2 py-1 text-xs font-semibold text-amber-100">Non-international T20</span>
            : <FormatBadge format={detail.format} />}
          <span>{detail.competition_name || 'Historical match'}</span>
        </div>
        <div className="match-versus">
          <div>
            <CountryFlag team={detail.team_a} size="lg" />
            <h1>{detail.team_a || 'TBD'}</h1>
          </div>
          <span className="match-vs-disc">VS</span>
          <div>
            <CountryFlag team={detail.team_b} size="lg" />
            <h1>{detail.team_b || 'TBD'}</h1>
          </div>
        </div>
        <p className="match-result">{detail.result || 'Result unavailable'}</p>
        <div className="match-meta">
          <span><CalendarDays /> {detail.match_date || 'Date unavailable'}</span>
          <span><MapPin /> {detail.venue || 'Venue unavailable'}</span>
          {detail.winner && <span><Trophy /> {detail.winner}</span>}
        </div>
      </section>

      {detail.classification_review && detail.scope_note && (
        <div className="card-solid space-y-2 border border-amber-300/20 p-4 text-sm text-amber-100" role="note" aria-label="Match classification">
          <p>{detail.scope_note}</p>
          <p className="text-xs text-gray-400">This scorecard is retained as a historical record. This fixture is excluded from official international statistics.</p>
          <p className="text-xs"><Link to="/coverage" className="text-brand-300 underline underline-offset-2">Data coverage</Link>{detail.classification_review.source_urls.map((url, index) => <span key={url}> · <a {...externalLinkProps(url)} className="text-brand-300 underline underline-offset-2">Classification source{detail.classification_review!.source_urls.length > 1 ? ` ${index + 1}` : ''}</a></span>)}</p>
        </div>
      )}

      {scorecard.isLoading ? (
        <Skeleton className="h-96 w-full rounded-[20px]" />
      ) : scorecard.isError ? (
        <div className="card-solid"><ErrorCard title="Scorecard unavailable" message="The match summary is available, but its detailed scorecard could not be loaded." onRetry={() => scorecard.refetch()} /></div>
      ) : innings.length === 0 ? (
        <div className="card-solid"><EmptyState title="No scorecard data" message="A ball-by-ball scorecard has not been generated for this match." /></div>
      ) : (
        <section className="card-solid scorecard-panel overflow-hidden">
          <div className="panel-header flex-wrap gap-3">
            <div>
              <p className="panel-kicker">Full scorecard</p>
              <h2 className="mt-1 font-display text-sm font-semibold text-white">Innings breakdown</h2>
            </div>
            <div className="tabs scorecard-innings-tabs max-w-full overflow-x-auto" aria-label="Choose innings">
              {innings.map((item, index) => (
                <button type="button" key={item.innings_number} aria-pressed={index === activeInnings} aria-label={`${item.team || 'Team'} innings ${item.innings_number}, ${item.runs ?? 'unknown'} for ${item.wickets ?? 'unknown'}`} onClick={() => setActiveInnings(index)} className={`tab inline-flex items-center gap-1.5 whitespace-nowrap ${index === activeInnings ? 'tab-active' : 'tab-inactive'}`}>
                  <CountryFlag team={item.team} size="sm" /> {item.team || `Innings ${item.innings_number}`} · {item.runs ?? '—'}/{item.wickets ?? '—'}
                </button>
              ))}
            </div>
          </div>

          {selected && (
            <>
              <div className="innings-scoreline">
                <div><span>Score</span><strong>{selected.runs ?? '—'}/{selected.wickets ?? '—'}</strong></div>
                <div><span>Overs</span><strong>{selected.overs ?? '—'}</strong></div>
                <div><span>Extras</span><strong>{selected.extras ?? '—'}</strong></div>
                <div><span>Batting side</span><strong className="flex items-center gap-2"><CountryFlag team={selected.team} size="sm" />{selected.team || '—'}</strong></div>
              </div>

              <div className="scorecard-block">
                <h3>Batting</h3>
                <div className="scorecard-table-wrap">
                  <table className="table scorecard-table scorecard-batting-table" aria-label={`${selected.team || 'Selected innings'} batting scorecard`}>
                    <colgroup><col className="scorecard-player-col" /><col className="scorecard-dismissal-desktop" /><col className="scorecard-runs-col" /><col className="scorecard-balls-col" /><col className="scorecard-boundary-col" /><col className="scorecard-boundary-col" /><col className="scorecard-rate-col" /></colgroup>
                    <thead><tr><th scope="col">Batter</th><th scope="col" className="scorecard-dismissal-desktop">Dismissal</th><th scope="col" className="text-right" aria-label="Runs">R</th><th scope="col" className="text-right" aria-label="Balls faced">B</th><th scope="col" className="text-right" aria-label="Fours">4s</th><th scope="col" className="text-right" aria-label="Sixes">6s</th><th scope="col" className="text-right" aria-label="Strike rate">SR</th></tr></thead>
                    <tbody>
                      {selected.batting.map((player) => (
                        <tr key={player.player_id || player.player_name}>
                          <td className="scorecard-player-cell">
                            <span className="scorecard-player-identity flex items-center gap-2">
                              <PlayerPortrait name={player.player_name} imageUrl={player.image_url} size="xs" />
                              <span className="scorecard-player-name">{player.player_id ? <Link className="font-semibold text-gray-100 hover:text-brand-300" to={`/players/${player.player_id}`}>{player.player_name}</Link> : player.player_name}</span>
                            </span>
                            <span className="scorecard-dismissal-mobile">{player.dismissal || 'not out'}</span>
                          </td>
                          <td className="scorecard-dismissal-desktop max-w-[260px] truncate text-gray-500">{player.dismissal || 'not out'}</td>
                          <td className="text-right font-mono font-bold text-white">{player.runs ?? '—'}</td>
                          <td className="text-right font-mono">{player.balls ?? '—'}</td>
                          <td className="text-right font-mono">{player.fours ?? '—'}</td>
                          <td className="text-right font-mono">{player.sixes ?? '—'}</td>
                          <td className="text-right font-mono text-brand-300">{player.strike_rate?.toFixed(1) ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="scorecard-block border-t border-white/[.07]">
                <h3>Bowling</h3>
                <div className="scorecard-table-wrap">
                  <table className="table scorecard-table scorecard-bowling-table" aria-label={`${selected.team || 'Selected innings'} bowling scorecard`}>
                    <colgroup><col className="scorecard-player-col" /><col className="scorecard-overs-col" /><col className="scorecard-maidens-col" /><col className="scorecard-runs-col" /><col className="scorecard-wickets-col" /><col className="scorecard-rate-col" /></colgroup>
                    <thead><tr><th scope="col">Bowler</th><th scope="col" className="text-right" aria-label="Overs">O</th><th scope="col" className="text-right" aria-label="Maidens">M</th><th scope="col" className="text-right" aria-label="Runs conceded">R</th><th scope="col" className="text-right" aria-label="Wickets">W</th><th scope="col" className="text-right" aria-label="Economy">Econ</th></tr></thead>
                    <tbody>
                      {selected.bowling.map((player) => (
                        <tr key={player.player_id || player.player_name}>
                          <td className="scorecard-player-cell">
                            <span className="scorecard-player-identity flex items-center gap-2">
                              <PlayerPortrait name={player.player_name} imageUrl={player.image_url} size="xs" />
                              <span className="scorecard-player-name">{player.player_id ? <Link className="font-semibold text-gray-100 hover:text-brand-300" to={`/players/${player.player_id}`}>{player.player_name}</Link> : player.player_name}</span>
                            </span>
                          </td>
                          <td className="text-right font-mono">{player.overs ?? '—'}</td>
                          <td className="text-right font-mono">{player.maidens ?? '—'}</td>
                          <td className="text-right font-mono">{player.runs ?? '—'}</td>
                          <td className="text-right font-mono font-bold text-white">{player.wickets ?? '—'}</td>
                          <td className="text-right font-mono text-brand-300">{player.economy?.toFixed(2) ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}
        </section>
      )}
    </div>
  )
}
