/**
 * Centralized API client for Crease.
 * 
 * All requests go through /api/* which is proxied to the backend.
 * In production, the VITE_API_URL env var overrides the base URL.
 * 
 * IMPORTANT: The browser communicates only with our backend.
 * CRICKETDATA_API_KEY is never exposed to the frontend.
 */

import { createCatalogBootstrap, isHistoricalEndpoint, withCatalogVersion } from './catalogCache'

const API_BASE = import.meta.env.VITE_API_URL || '/api'

export class ApiError extends Error {
  status: number
  body: string

  constructor(status: number, body: string) {
    super(`API error ${status}: ${body}`)
    this.name = 'ApiError'
    this.status = status
    this.body = body
  }
}

async function requestJson<T>(endpoint: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${endpoint}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  })
  if (!response.ok) throw new ApiError(response.status, await response.text() || response.statusText)
  return response.json()
}

const catalogBootstrap = createCatalogBootstrap(() => requestJson<CatalogStatus>('/catalog/status'))

function abortable<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise
  if (signal.aborted) return Promise.reject(new DOMException('Aborted', 'AbortError'))
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException('Aborted', 'AbortError'))
    signal.addEventListener('abort', abort, { once: true })
    void promise.then(resolve, reject).finally(() => signal.removeEventListener('abort', abort))
  })
}

export async function fetchJson<T>(endpoint: string, init?: RequestInit): Promise<T> {
  if ((!init?.method || init.method.toUpperCase() === 'GET') && isHistoricalEndpoint(endpoint)) {
    await abortable(catalogBootstrap.ready(), init?.signal || undefined)
  }
  const versionedEndpoint = !init?.method || init.method.toUpperCase() === 'GET'
    ? withCatalogVersion(endpoint)
    : endpoint
  return requestJson<T>(versionedEndpoint, init)
}

// ============================================================
// Query Key Factories
// ============================================================

export const queryKeys = {
  // Player
  player: {
    all: ['players'] as const,
    list: (params?: Record<string, string>) => ['players', 'list', params] as const,
    detail: (id: string, format?: string) => ['players', 'detail', id, format] as const,
    impact: (id: string, format?: string) => ['players', 'impact', id, format] as const,
    batting: (id: string, format?: string) => ['players', 'batting', id, format] as const,
    bowling: (id: string, format?: string) => ['players', 'bowling', id, format] as const,
    matchups: (id: string, type?: string) => ['players', 'matchups', id, type] as const,
    affiliations: (id: string) => ['players', 'affiliations', id] as const,
    career: (id: string) => ['players', 'career', id] as const,
    byYear: (id: string, format: string) => ['players', 'byYear', id, format] as const,
    byCompetition: (id: string, format: string) => ['players', 'byCompetition', id, format] as const,
    bySeason: (id: string, format: string) => ['players', 'bySeason', id, format] as const,
    vsOpponent: (id: string, format: string) => ['players', 'vsOpponent', id, format] as const,
    atVenue: (id: string, format: string) => ['players', 'atVenue', id, format] as const,
    history: (id: string, format: string) => ['players', 'history', id, format] as const,
    progression: (id: string, format: string) => ['players', 'progression', id, format] as const,
  },
  // Team
  team: {
    all: ['teams'] as const,
    list: (params?: Record<string, string>) => ['teams', 'list', params] as const,
    detail: (id: string, format?: string) => ['teams', 'detail', id, format] as const,
    analytics: (id: string, format?: string) => ['teams', 'analytics', id, format] as const,
    byFormat: (id: string) => ['teams', 'byFormat', id] as const,
    byYear: (id: string, format: string) => ['teams', 'byYear', id, format] as const,
    vsTeam: (id: string, opponentId: string, format?: string) => ['teams', 'vsTeam', id, opponentId, format] as const,
    atVenue: (id: string, format: string) => ['teams', 'atVenue', id, format] as const,
    byCompetition: (id: string) => ['teams', 'byCompetition', id] as const,
    history: (id: string, format: string) => ['teams', 'history', id, format] as const,
    trend: (id: string, format: string) => ['teams', 'trend', id, format] as const,
  },
  // Match
  match: {
    all: ['matches'] as const,
    list: (params?: Record<string, string>) => ['matches', 'list', params] as const,
    detail: (id: string) => ['matches', 'detail', id] as const,
    scorecard: (id: string) => ['matches', 'scorecard', id] as const,
  },
  // Venue
  venue: {
    all: ['venues'] as const,
    list: (params?: Record<string, string>) => ['venues', 'list', params] as const,
    analytics: (id: string, format?: string) => ['venues', 'analytics', id, format] as const,
    byFormat: (id: string) => ['venues', 'byFormat', id] as const,
    teams: (id: string, format: string) => ['venues', 'teams', id, format] as const,
    players: (id: string, format: string) => ['venues', 'players', id, format] as const,
  },
  // Competition
  competition: {
    all: ['competitions'] as const,
    list: (params?: Record<string, string>) => ['competitions', 'list', params] as const,
    detail: (id: string) => ['competitions', 'detail', id] as const,
    seasons: (id: string) => ['competitions', 'seasons', id] as const,
    summary: (id: string) => ['competitions', 'summary', id] as const,
    dashboard: (id: string, seasonId?: string) => ['competitions', 'dashboard', id, seasonId] as const,
    seasonMatches: (seasonId: string) => ['competitions', 'seasonMatches', seasonId] as const,
  },
  // Matchups
  matchup: {
    all: ['matchups'] as const,
    list: (params?: Record<string, string>) => ['matchups', 'list', params] as const,
    detail: (batterId: string, bowlerId: string, format?: string) => ['matchups', 'detail', batterId, bowlerId, format] as const,
  },
  // Rankings
  ranking: {
    platform: (format: string, category: string) => ['rankings', 'platform', format, category] as const,
    icc: (format: string, category: string) => ['rankings', 'icc', format, category] as const,
  },
  // Live
  live: {
    matches: ['live', 'matches'] as const,
    match: (id: string) => ['live', 'match', id] as const,
  },
  // Analytics
  analytics: {
    dataCompleteness: ['analytics', 'dataCompleteness'] as const,
  },
  catalog: {
    status: ['catalog', 'status'] as const,
  },
} as const

export interface CatalogStatus {
  source: string
  latest_match_date: string | null
  last_success_at: string | null
  last_attempt_at: string | null
  last_status: string | null
  catalog_revision: string | null
  pending_review: number
  batch_pending?: boolean
  next_retry_at?: string | null
  coverage: {
    scope: string
    formats: string[]
    career_totals?: string
    advanced_analytics?: string
  }
  update_schedule: string
  source_delay_notice: string
}

export const catalogApi = {
  getStatus: (signal?: AbortSignal) => abortable(catalogBootstrap.status(), signal),
}

export interface SearchSuggestion {
  id: string
  kind: 'player' | 'competition'
  label: string
  subtitle: string
  href: string
  image_url?: string | null
}

export interface SearchSuggestionsResponse {
  query: string
  suggestions: SearchSuggestion[]
}

export const searchApi = {
  suggestions: (query: string, format: string, signal?: AbortSignal) => fetchJson<SearchSuggestionsResponse>(
    `/search/suggestions?${new URLSearchParams({ q: query, format })}`, { signal },
  ),
}

// ============================================================
// API Functions (for use with React Query)
// ============================================================

// Player API
export const playerApi = {
  list: (params?: {
    format?: string
    role?: string
    country?: string
    search?: string
    sort_by?: string
    sort_order?: string
    limit?: number
    offset?: number
    full_members_only?: boolean
    recent_only?: boolean
    competition?: string
    season?: string
  }) => {
    // Lists need the score and its explanation, not every intermediate impact
    // calculation. Full methodology remains available on the player profile.
    const query = new URLSearchParams({ compact: 'true' })
    if (params?.format) query.set('format', params.format)
    if (params?.role) query.set('role', params.role)
    if (params?.country) query.set('country', params.country)
    if (params?.search) query.set('search', params.search)
    if (params?.sort_by) query.set('sort_by', params.sort_by)
    if (params?.sort_order) query.set('sort_order', params.sort_order)
    if (params?.limit) query.set('limit', String(params.limit))
    if (params?.offset) query.set('offset', String(params.offset))
    if (params?.full_members_only) query.set('full_members_only', 'true')
    if (params?.recent_only) query.set('recent_only', 'true')
    if (params?.competition) query.set('competition', params.competition)
    if (params?.season) query.set('season', params.season)
    return fetchJson<PlayerListResponse>(`/players/?${query}`)
  },
  
  get: (id: string, format?: string) => {
    const query = format ? `?format=${format}` : ''
    return fetchJson<PlayerDetail>(`/players/${id}${query}`)
  },
  
  getImpact: (id: string, format?: string) => {
    const query = format ? `?format=${format}` : ''
    return fetchJson<PlayerImpactResponse>(`/players/${id}/impact${query}`)
  },
  
  getBatting: (id: string, format?: string) => {
    const query = format ? `?format=${format}` : ''
    return fetchJson<PlayerBattingStats>(`/players/${id}/batting${query}`)
  },
  
  getBowling: (id: string, format?: string) => {
    const query = format ? `?format=${format}` : ''
    return fetchJson<PlayerBowlingStats>(`/players/${id}/bowling${query}`)
  },
  
  getMatchups: (id: string, type: 'batting' | 'bowling' = 'batting', format?: string) => {
    const query = new URLSearchParams({ type })
    if (format) query.set('format', format)
    return fetchJson<{ player_id: string; type: string; matchups: PlayerMatchupRow[] }>(`/players/${id}/matchups?${query}`)
  },
  
  getAffiliations: (id: string) => {
    return fetchJson<{ player_id: string; affiliations: PlayerAffiliation[]; total: number }>(`/players/${id}/affiliations`)
  },
  
  // Analytics
  getCareer: (id: string) => fetchJson<PlayerCareer>(`/analytics/players/${id}/career`),
  getByYear: (id: string, format: string, batting = true) => 
    fetchJson<{ player_id: string; format: string; by_year: YearlyStats[] }>(`/analytics/players/${id}/by-year?format=${format}&batting=${batting}`),
  getByCompetition: (id: string, format: string, batting = true) => 
    fetchJson<{ player_id: string; format: string; by_competition: CompetitionStats[] }>(`/analytics/players/${id}/by-competition?format=${format}&batting=${batting}`),
  getBySeason: (id: string, format: string, batting = true) => 
    fetchJson<{ player_id: string; format: string; by_season: SeasonStats[] }>(`/analytics/players/${id}/by-season?format=${format}&batting=${batting}`),
  getVsOpponent: (id: string, format: string, batting = true) => 
    fetchJson<{ player_id: string; format: string; vs_opponent: OpponentStats[] }>(`/analytics/players/${id}/vs-opponent?format=${format}&batting=${batting}`),
  getAtVenue: (id: string, format: string) => 
    fetchJson<{ player_id: string; format: string; at_venue: VenuePlayerStats[] }>(`/analytics/players/${id}/at-venue?format=${format}`),
  getHistory: (id: string, format: string, limit = 20) => 
    fetchJson<{ player_id: string; format: string; matches: MatchHistoryRow[] }>(`/analytics/players/${id}/history?format=${format}&limit=${limit}`),
  getProgression: (id: string, format: string) => 
    fetchJson<{ player_id: string; format: string; progression: ProgressionPoint[] }>(`/analytics/players/${id}/progression?format=${format}`),
}

// Team API
export const teamApi = {
  list: (params?: { format?: string; sort_by?: string; limit?: number; full_members_only?: boolean; recent_only?: boolean }) => {
    const query = new URLSearchParams()
    if (params?.format) query.set('format', params.format)
    if (params?.sort_by) query.set('sort_by', params.sort_by)
    if (params?.limit) query.set('limit', String(params.limit))
    if (params?.full_members_only) query.set('full_members_only', 'true')
    if (params?.recent_only) query.set('recent_only', 'true')
    return fetchJson<{ teams: TeamRow[]; total: number }>(`/teams/?${query}`)
  },
  
  get: (id: string, format?: string) => {
    const query = format ? `?format=${format}` : ''
    return fetchJson<TeamDetail>(`/teams/${id}${query}`)
  },
  
  getAnalytics: (id: string, format?: string) => {
    const query = format ? `?format=${format}` : ''
    return fetchJson<TeamAnalytics>(`/teams/${id}/analytics${query}`)
  },
  
  getByFormat: (id: string) => fetchJson<{ team_id: string; by_format: FormatStats[] }>(`/analytics/teams/${id}/by-format`),
  getByYear: (id: string, format: string) => 
    fetchJson<{ team_id: string; format: string; by_year: TeamYearStats[] }>(`/analytics/teams/${id}/by-year?format=${format}`),
  getVsTeam: (id: string, opponentId: string, format?: string) => {
    const query = format ? `?format=${format}` : ''
    return fetchJson<TeamVsTeamResult>(`/analytics/teams/${id}/vs-team/${opponentId}${query}`)
  },
  getHistory: (id: string, format: string, limit = 20) => 
    fetchJson<{ team_id: string; format: string; matches: MatchHistoryRow[] }>(`/analytics/teams/${id}/history?format=${format}&limit=${limit}`),
}

// Match API
export const matchApi = {
  list: (params?: {
    format?: string
    team?: string
    competition?: string
    season?: string
    limit?: number
    offset?: number
    full_members_only?: boolean
    recent_only?: boolean
    completed_only?: boolean
  }) => {
    const query = new URLSearchParams()
    if (params?.format) query.set('format', params.format)
    if (params?.team) query.set('team', params.team)
    if (params?.competition) query.set('competition', params.competition)
    if (params?.season) query.set('season', params.season)
    if (params?.limit) query.set('limit', String(params.limit))
    if (params?.offset) query.set('offset', String(params.offset))
    if (params?.full_members_only) query.set('full_members_only', 'true')
    if (params?.recent_only) query.set('recent_only', 'true')
    if (params?.completed_only) query.set('completed_only', 'true')
    return fetchJson<{ matches: MatchRow[]; total: number; limit: number; offset: number }>(`/matches/?${query}`)
  },
  
  get: (id: string) => fetchJson<MatchDetail>(`/matches/${id}`),
  
  getScorecard: (id: string) => fetchJson<MatchScorecard>(`/analytics/matches/${id}/detail`),
}

// Venue API
export const venueApi = {
  list: (params?: { format?: string; country?: string; limit?: number; full_members_only?: boolean; recent_only?: boolean }) => {
    const query = new URLSearchParams()
    if (params?.format) query.set('format', params.format)
    if (params?.country) query.set('country', params.country)
    if (params?.limit) query.set('limit', String(params.limit))
    if (params?.full_members_only) query.set('full_members_only', 'true')
    if (params?.recent_only) query.set('recent_only', 'true')
    return fetchJson<{ venues: VenueRow[]; total: number }>(`/venues/?${query}`)
  },
  
  getAnalytics: (id: string, format?: string) => {
    const query = format ? `?format=${format}` : ''
    return fetchJson<VenueAnalytics>(`/venues/${id}/analytics${query}`)
  },
  
  getByFormat: (id: string) => fetchJson<{ venue_id: string; by_format: FormatStats[] }>(`/analytics/venues/${id}/by-format`),
}

// Competition API
export const competitionApi = {
  list: (params?: { format?: string; limit?: number }) => {
    const query = new URLSearchParams()
    if (params?.format) query.set('format', params.format)
    if (params?.limit) query.set('limit', String(params.limit))
    return fetchJson<{ competitions: CompetitionRow[]; total: number }>(`/competitions/?${query}`)
  },
  
  get: (id: string) => fetchJson<CompetitionDetail>(`/competitions/${id}`),
  
  getSeasons: (id: string) => fetchJson<{ seasons: SeasonRow[]; total: number }>(`/competitions/${id}/seasons`),
  
  getSummary: (id: string) => fetchJson<CompetitionSummary>(`/analytics/competitions/${id}/summary`),

  resolve: (query: string) => fetchJson<CompetitionSearchResponse>(
    `/competitions/search?q=${encodeURIComponent(query)}`
  ),

  getDashboard: (id: string, seasonId?: string) => {
    const query = seasonId ? `?season_id=${encodeURIComponent(seasonId)}` : ''
    return fetchJson<TournamentDashboard>(`/competitions/${id}/dashboard${query}`)
  },
}

// Matchup API
export const matchupApi = {
  list: (params?: { format?: string; limit?: number }) => {
    const query = new URLSearchParams()
    if (params?.format) query.set('format', params.format)
    if (params?.limit) query.set('limit', String(params.limit))
    return fetchJson<{ matchups: MatchupRow[]; total: number }>(`/matchups/?${query}`)
  },
}

// Rankings API
export const rankingApi = {
  getPlatform: (format: string, category: string, limit = 25) =>
    fetchJson<{ source: string; format: string; category: string; rankings: RankingRow[]; total: number }>(
      `/rankings/platform?format=${format}&category=${category}&limit=${limit}`
    ),
  
  getIcc: (format: string, category: string) =>
    fetchJson<IccRankingsResponse>(
      `/rankings/icc?format=${format}&category=${category}`
    ),
}

// Live API
export const liveApi = {
  getMatches: () => fetchJson<LiveMatchesResponse>('/live/'),
  getMatchState: (matchId: string) => fetchJson<LiveMatchDetail>(`/live/${matchId}`),
}

// ============================================================
// Type Definitions
// ============================================================

export type ImpactContext = 'recent' | 'career' | 'season'

export interface ImpactDetails {
  description?: string
  model_version?: string
  provisional?: boolean
  formats?: Array<{
    format: string
    weight: number
    score: number | null
    batting_score?: number | null
    bowling_score?: number | null
    provisional?: boolean
  }>
  [key: string]: unknown
}

export interface PlayerStatsWindow {
  start: string
  end: string
  label?: string
}

export interface RecentCoverageCounts {
  source_indexed_matches: number
  complete_matches: number
  complete_scorecard_matches: number
  no_play_matches: number
  missing_matches: number
  incomplete_scorecards: number
  pending_matches: number
  review_matches: number
  unavailable_matches: number
  held_identity_matches: number
  classified_matches: number
}

/** Completeness against a dated provider index, never all official fixtures. */
export interface RecentCoverage extends RecentCoverageCounts {
  window: PlayerStatsWindow
  format: string
  scope: 'source_indexed'
  status: 'complete_for_source' | 'partial' | 'unavailable'
  globally_verified: boolean
  checked_at: string | null
  latest_source_match_date: string | null
  sources: Array<{ name: string; url: string | null; checked_at: string | null }>
  formats: Array<RecentCoverageCounts & { format: string }>
  message: string
  caveat: string
}

export interface CareerCoverage {
  scope: 'full_career' | 'partial_catalog'
  complete: boolean
  sources: Array<{ format: string; name: string; url: string; checked_at: string | null }>
  unverified_formats?: string[]
  withheld_formats?: string[]
  scope_note?: string | null
}

export interface PlayerClassificationReview {
  status: 'match_classification_review'
  message: string
  reason: string
  formats: string[]
  withheld_formats?: string[]
  match_ids: string[]
  source_urls: string[]
  matches: Array<{
    id: string
    external_id: string | null
    original_format: string
    scope: string
    match_date?: string | null
    team_a?: string | null
    team_b?: string | null
  }>
}

export interface MatchClassificationReview {
  status: 'match_classification_review'
  scope: string
  message: string
  source_urls: string[]
  reviewed_at?: string
}

export interface PlayerRow {
  id: string
  name: string
  full_name: string | null
  image_url: string | null
  role: string | null
  primary_skill?: 'batting' | 'bowling' | null
  role_detail?: 'batting_allrounder' | 'bowling_allrounder' | null
  country: string | null
  team_name: string | null
  impact_score: number | null
  impact_context?: ImpactContext
  impact_details?: ImpactDetails | null
  career_coverage?: CareerCoverage | null
  matches?: number | null
  batting_innings?: number | null
  bowling_innings?: number | null
  last_match_date?: string | null
  batting_average: number | null
  strike_rate: number | null
  career_runs: number | null
  career_wickets: number | null
  economy?: number | null
  bowling_average?: number | null
  bowling_strike_rate?: number | null
}

export interface PlayerListResponse {
  players: PlayerRow[]
  total: number
  limit: number
  offset: number
  sort_by?: string
  sort_order?: 'asc' | 'desc'
  format?: string
  impact_context?: ImpactContext
  window?: PlayerStatsWindow | null
  coverage?: RecentCoverage | null
  qualification?: {
    metric: string
    scope: '18_months' | 'career' | 'season'
    format?: string
    min_runs?: number
    min_wickets?: number
    min_balls?: number
    min_innings: number
    sort_order?: 'asc' | 'desc'
    description: string
  } | null
  competition?: { id: string; name: string }
  season?: {
    id: string
    name: string
    start_date: string | null
    end_date: string | null
    matches: number
    last_match_date: string | null
  }
}

export interface PlayerDetail {
  id: string
  canonical_id?: string | null
  requested_id?: string | null
  display_name?: string | null
  format?: string
  name: string
  full_name: string | null
  image_url: string | null
  role: string | null
  role_label?: string | null
  primary_skill?: 'batting' | 'bowling' | null
  role_detail?: 'batting_allrounder' | 'bowling_allrounder' | null
  role_source?: string | null
  role_source_url?: string | null
  profile_source_url?: string | null
  career_spans?: Array<{ format: string; first_match_date: string | null; last_match_date: string | null; source: string; source_url: string }>
  identity_review?: {
    status: string
    message: string
    profiles?: Array<{ id: string; name: string; country?: string | null; role?: string | null; formats: string[] }>
  } | null
  classification_review?: PlayerClassificationReview | null
  scope_note?: string | null
  country: string | null
  team_name: string | null
  batting_style: string | null
  bowling_style: string | null
  bowling_type: string | null
  impact_score: number | null
  impact_context?: ImpactContext
  impact_details?: ImpactDetails | null
  career_coverage?: CareerCoverage | null
  matches: number | null
  innings: number | null
  runs: number | null
  batting_average: number | null
  strike_rate: number | null
  highest_score: number | null
  fours: number | null
  sixes: number | null
  fifties: number | null
  hundreds: number | null
  balls_faced: number | null
  not_outs: number | null
  boundary_pct: number | null
  dot_ball_pct: number | null
  powerplay_runs: number | null
  powerplay_strike_rate: number | null
  middle_runs: number | null
  middle_strike_rate: number | null
  death_runs: number | null
  death_strike_rate: number | null
  bowling?: {
    matches: number | null
    innings: number | null
    overs: number | null
    balls_bowled: number | null
    wickets: number | null
    runs_conceded: number | null
    bowling_average: number | null
    strike_rate: number | null
    economy: number | null
    dot_ball_pct: number | null
  } | null
}

export interface PlayerImpactResponse {
  player_id: string
  format?: string
  impact_score: number | null
  impact_context: ImpactContext
  components: ImpactDetails
  impact_details: ImpactDetails
}

export interface PlayerBattingStats {
  player_id?: string
  format?: string
  period?: string
  matches: number | null
  innings: number | null
  runs: number | null
  batting_average: number | null
  strike_rate: number | null
  highest_score: number | null
  fours: number | null
  sixes: number | null
  fifties: number | null
  hundreds: number | null
  balls_faced: number | null
  not_outs: number | null
  boundary_pct: number | null
  dot_ball_pct: number | null
  powerplay_runs: number | null
  powerplay_strike_rate: number | null
  middle_runs: number | null
  middle_strike_rate: number | null
  death_runs: number | null
  death_strike_rate: number | null
}

export interface PlayerBowlingStats {
  player_id?: string
  format?: string
  period?: string
  matches: number | null
  innings: number | null
  overs: number | null
  balls_bowled: number | null
  wickets: number | null
  runs_conceded: number | null
  bowling_average: number | null
  strike_rate: number | null
  economy: number | null
  dot_ball_pct: number | null
}

export interface PlayerMatchupRow {
  opponent_id: string
  opponent_name: string
  total_balls: number
  total_runs: number
  total_wickets: number
  strike_rate: number
  batting_average: number | null
  dot_balls: number
  boundaries: number
  sixes: number
}

export interface PlayerAffiliation {
  id: string
  format: string
  season: string | null
  is_current: boolean
  team_name: string
  team_short: string | null
  competition_name: string | null
  start_date: string | null
  end_date: string | null
}

export interface PlayerCareer {
  player_id: string
  formats: {
    format: string
    matches: number
    innings: number
    runs: number
    average: number
    strike_rate: number
    wickets: number | null
    economy: number | null
  }[]
}

export interface YearlyStats {
  year: number
  matches: number
  innings: number
  runs: number
  average: number | null
  strike_rate: number | null
  not_outs?: number
  hundreds?: number
  fifties?: number
}

export interface CompetitionStats {
  competition_id: string | null
  competition_name: string | null
  matches: number
  innings: number
  runs: number
  average: number | null
  strike_rate: number | null
}

export interface SeasonStats {
  season_id: string | null
  season_name: string | null
  competition_name: string | null
  matches: number
  innings: number
  runs: number
  average: number | null
  strike_rate: number | null
}

export interface OpponentStats {
  opponent_id: string | null
  opponent_name: string | null
  matches: number
  innings: number
  runs: number
  average: number | null
  strike_rate: number | null
  wickets?: number | null
}

export interface VenuePlayerStats {
  venue_id: string | null
  venue_name: string | null
  matches: number
  innings: number
  runs: number
  average: number | null
  strike_rate: number | null
}

export interface MatchHistoryRow {
  match_id: string
  match_date: string | null
  team_a: string | null
  team_b: string | null
  venue: string | null
  competition: string | null
  result: string | null
  runs: number | null
  balls: number | null
  not_out: boolean | null
  wickets_taken: number | null
  overs_bowled: number | null
  runs_conceded: number | null
}

export interface ProgressionPoint {
  year: number
  cumulative_runs: number | null
  cumulative_matches: number | null
  cumulative_innings: number | null
}

export interface TeamRow {
  scope_note?: string | null
  statistics_source?: string
  id: string
  name: string
  short_name: string | null
  country: string | null
  matches: number | null
  wins: number | null
  losses: number | null
  win_rate: number | null
  batting_strength_score: number | null
  bowling_strength_score: number | null
  overall_strength_score: number | null
  avg_first_innings_score: number | null
  avg_second_innings_score: number | null
  avg_economy: number | null
  chasing_win_pct: number | null
  defending_win_pct: number | null
}

export interface TeamDetail extends TeamRow {}

export interface TeamAnalytics {
  scope_note?: string | null
  statistics_source?: string
  team_id: string
  format: string
  period: string
  matches: number | null
  wins: number | null
  losses: number | null
  win_rate: number | null
  avg_first_innings_score: number | null
  avg_second_innings_score: number | null
  avg_economy: number | null
  chasing_win_pct: number | null
  defending_win_pct: number | null
  batting_strength_score: number | null
  bowling_strength_score: number | null
  overall_strength_score: number | null
}

export interface FormatStats {
  format: string
  matches: number
  wins: number | null
  losses: number | null
  win_rate: number | null
}

export interface TeamYearStats {
  year: number
  matches: number
  wins: number | null
  losses: number | null
  win_rate: number | null
}

export interface TeamVsTeamResult {
  team_a_id: string
  team_b_id: string
  format: string | null
  matches: number
  team_a_wins: number
  team_b_wins: number
  draws: number
  ties: number
  no_results: number
}

export interface MatchRow {
  id: string
  match_date: string | null
  format: string
  win_margin: number | null
  win_type: string | null
  result_type: string | null
  team_a: string | null
  team_b: string | null
  winner: string | null
  venue: string | null
  toss_decision: string | null
  competition_name: string | null
  season_name: string | null
  result: string
  score_team_a: string | null
  score_team_b: string | null
}

export interface MatchDetail extends MatchRow {
  original_format?: string
  scope_note?: string | null
  classification_scope?: string
  classification_review?: MatchClassificationReview | null
}

export interface MatchScorecard {
  match_id: string
  format: string | null
  match_date: string | null
  team_a: string | null
  team_b: string | null
  venue: string | null
  result: string | null
  innings: {
    innings_number: number
    team: string | null
    team_id: string | null
    runs: number | null
    wickets: number | null
    overs: number | null
    extras: number | null
    batting: {
      player_id: string | null
      player_name: string
      image_url: string | null
      runs: number | null
      balls: number | null
      fours: number | null
      sixes: number | null
      strike_rate: number | null
      dismissal: string | null
    }[]
    bowling: {
      player_id: string | null
      player_name: string
      image_url: string | null
      overs: number | null
      maidens: number | null
      runs: number | null
      wickets: number | null
      economy: number | null
      extras?: number | null
    }[]
  }[]
}

export interface VenueRow {
  id: string
  name: string
  city: string | null
  country: string | null
  total_matches: number | null
  last_match_date: string | null
  avg_first_innings_score: number | null
  avg_second_innings_score: number | null
  chasing_win_pct: number | null
  pace_wickets_pct: number | null
}

export interface VenueAnalytics {
  scope_note?: string | null
  statistics_source?: string
  venue_id: string
  format: string
  name: string | null
  city: string | null
  country: string | null
  total_matches: number | null
  avg_first_innings_score: number | null
  avg_second_innings_score: number | null
  chasing_win_pct: number | null
  defending_win_pct: number | null
  pace_wickets_pct: number | null
  spin_wickets_pct: number | null
  highest_total: number | null
  lowest_total: number | null
}

export interface CompetitionRow {
  id: string
  name: string
  short_name: string | null
  format: string | null
  governing_body: string | null
  season: string | null
}

export interface CompetitionDetail extends CompetitionRow {
  seasons: SeasonRow[]
}

export interface SeasonRow {
  id: string
  name: string
  start_date: string | null
  end_date: string | null
}

export interface CompetitionSummary {
  competition_id: string
  name: string
  format: string | null
  total_matches: number
  seasons: {
    season_id: string
    season_name: string
    matches: number
    teams: number
  }[]
}

export interface CompetitionSearchMatch {
  id: string
  name: string
  short_name: string | null
  format: string
  season_id: string
  season_name: string
  start_date: string | null
  end_date: string | null
  match_count: number
  first_match_date: string | null
  last_match_date: string | null
  score: number
}

export interface CompetitionSearchResponse {
  query: string
  match: CompetitionSearchMatch | null
  results: CompetitionSearchMatch[]
}

export interface TournamentPlayerStats {
  id: string
  name: string
  full_name: string | null
  image_url: string | null
  country: string | null
  team_id: string | null
  team_name: string | null
  matches: number
  innings: number
  runs?: number
  balls_faced?: number
  fours?: number
  sixes?: number
  highest_score?: number | null
  fifties?: number
  hundreds?: number
  wickets?: number
  balls_bowled?: number
  runs_conceded?: number
  maidens?: number
  best_wickets?: number | null
  best_runs?: number | null
  average: number | null
  strike_rate?: number | null
  economy?: number | null
}

export interface TournamentDashboard {
  competition: CompetitionRow
  season: SeasonRow & {
    matches: number
    first_match_date: string | null
    last_match_date: string | null
  }
  seasons: (SeasonRow & {
    matches: number
    first_match_date: string | null
    last_match_date: string | null
  })[]
  overview: {
    matches: number
    statistical_matches?: number
    scorecards_indexed?: number
    teams: number
    venues: number
    runs: number
    wickets: number
    highest_total: number | null
    avg_first_innings: number | null
  }
  champion: { id: string; name: string } | null
  teams: {
    id: string
    name: string
    short_name: string | null
    country: string | null
    matches: number
    wins: number
    losses: number
    ties: number
    no_results: number
    win_rate: number | null
  }[]
  top_batters: TournamentPlayerStats[]
  top_bowlers: TournamentPlayerStats[]
  matches: MatchRow[]
  venues: {
    id: string
    name: string
    city: string | null
    country: string | null
    matches: number
    avg_first_innings: number | null
    highest_total: number | null
  }[]
  generated_through: string
}

export interface MatchupRow {
  batter_id: string
  bowler_id: string
  format: string
  total_balls: number
  total_runs: number
  total_wickets: number
  strike_rate: number
  batting_average: number | null
  dot_balls: number
  boundaries: number
  sixes: number
  batter_name: string | null
  bowler_name: string | null
  batter_image_url: string | null
  bowler_image_url: string | null
}

export interface RankingRow {
  id?: string
  rank: number
  name?: string
  country?: string | null
  team?: string | null
  team_name?: string | null
  rating?: number | null
  runs?: number | null
  wickets?: number | null
  batting_average?: number | null
  bowling_average?: number | null
  strike_rate?: number | null
  economy?: number | null
  impact_score?: number | null
  points?: number | null
  matches?: number | null
  change?: number | null
  career_best?: string | null
  player_id?: string | null
  team_id?: string | null
  source_id?: string | null
}

export interface IccRankingsResponse {
  format: string
  category?: string
  rankings: RankingRow[]
  total: number
  source: string | null
  fetched_at: string | null
  ranking_date: string | null
  cached: boolean
  stale: boolean
  provider_available: boolean
  official_url: string
  update_schedule: string
}

export interface LiveMatch {
  match_id: string
  external_id: string | null
  team_a: string | null
  team_b: string | null
  team_a_id: string | null
  team_b_id: string | null
  format: string | null
  competition: string | null
  venue: string | null
  status: string | null
  start_time: string | null
  score_team_a: string | null
  score_team_b: string | null
  result: string | null
}

export interface LiveMatchesResponse {
  refresh_after_seconds?: number
  matches: LiveMatch[]
  data: LiveMatch[]
  total: number
  source: string | null
  fetched_at: string | null
  cached: boolean
  stale: boolean
  provider_available: boolean
  error?: string
}

export interface LiveMatchDetail {
  match_id: string
  external_id: string | null
  team_a: string | null
  team_b: string | null
  team_a_id: string | null
  team_b_id: string | null
  format: string | null
  competition: string | null
  venue: string | null
  status: string | null
  result: string | null
  innings: {
    batting_team: string | null
    bowling_team: string | null
    score: string | null
    wickets: number | null
    overs: number | null
    run_rate: number | null
    target: number | null
    required_run_rate: number | null
  }
  players: {
    striker: string | null
    striker_id: string | null
    non_striker: string | null
    non_striker_id: string | null
    bowler: string | null
    bowler_id: string | null
  }
  start_time: string | null
  last_updated: string | null
  cached: boolean
  stale: boolean
  provider_available: boolean
}
