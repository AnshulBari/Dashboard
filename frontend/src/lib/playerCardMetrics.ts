import type { ImpactContext, PlayerRow } from './api'

export type PlayerSort = 'impact_score' | 'batting_average' | 'strike_rate' | 'career_runs'
  | 'career_wickets' | 'bowling_average' | 'bowling_strike_rate' | 'economy'

export interface PlayerMetric {
  key: string
  label: string
  value: number | null | undefined
  decimals: number
}

const BOWLING_SORTS = new Set(['career_wickets', 'wickets', 'bowling_average', 'bowling_strike_rate', 'economy'])
const BATTING_SORTS = new Set(['career_runs', 'runs', 'batting_average', 'strike_rate'])

export function playerSortOrder(sortBy: string): 'asc' | 'desc' {
  return ['bowling_average', 'bowling_strike_rate', 'economy'].includes(sortBy) ? 'asc' : 'desc'
}

export function validPlayerSort(value: string | null): PlayerSort {
  return value && ['impact_score', ...BOWLING_SORTS, ...BATTING_SORTS].includes(value)
    && value !== 'runs' && value !== 'wickets' ? value as PlayerSort : 'impact_score'
}

/** The selected leaderboard controls its statistics, independently of player role. */
export function usesBowlingStatistics(player: Partial<PlayerRow> | undefined, sortBy: string): boolean {
  if (BOWLING_SORTS.has(sortBy)) return true
  if (BATTING_SORTS.has(sortBy)) return false
  if (player?.primary_skill) return player.primary_skill === 'bowling'
  const role = `${player?.role || ''} ${player?.role_detail || ''}`.toLowerCase().replace(/[-_]/g, ' ')
  if (/\bbowler\b|\bbowling all\s*rounder\b/.test(role)) return true
  return (player?.bowling_innings || 0) > 0 && !(player?.batting_innings || player?.career_runs)
}

export function playerCardMetrics(player: Partial<PlayerRow> | undefined, sortBy: string, context: ImpactContext): PlayerMetric[] {
  const scope = context === 'recent' ? '18m' : context === 'season' ? 'Season' : 'Career'
  if (usesBowlingStatistics(player, sortBy)) {
    return [
      { key: 'bowling_average', label: 'Bowl avg', value: player?.bowling_average, decimals: 1 },
      sortBy === 'economy'
        ? { key: 'economy', label: 'Economy', value: player?.economy, decimals: 2 }
        : { key: 'bowling_strike_rate', label: 'Bowl SR', value: player?.bowling_strike_rate, decimals: 1 },
      { key: 'career_wickets', label: `${scope} wickets`, value: player?.career_wickets, decimals: 0 },
    ]
  }
  return [
    { key: 'batting_average', label: 'Bat avg', value: player?.batting_average, decimals: 1 },
    { key: 'strike_rate', label: 'Bat SR', value: player?.strike_rate, decimals: 1 },
    { key: 'career_runs', label: `${scope} runs`, value: player?.career_runs, decimals: 0 },
  ]
}

export function displayPlayerMetric(metric: PlayerMetric): string {
  if (metric.value == null || !Number.isFinite(metric.value)) return '—'
  return metric.decimals ? metric.value.toFixed(metric.decimals) : metric.value.toLocaleString()
}

/** IPL leaderboard context must not become the player's default career profile. */
export function playerProfileHref(id: string, format: string): string {
  return `/players/${id}${format === 'International' || format === 'T20' ? '' : `?format=${format}`}`
}

export function playerLeaderboardHref(format: string, sortBy: string): string {
  const query = new URLSearchParams()
  if (format !== 'International') query.set('format', format)
  if (sortBy !== 'impact_score') query.set('sort', sortBy)
  return `/players${query.size ? `?${query}` : ''}`
}
