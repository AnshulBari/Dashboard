// The free embedded feed is independent of the optional, metered backend API.
// Set VITE_LIVE_SCORE_SOURCE=cricketdata to use native scorecards instead.
export const USE_CRICKET_PULSE = import.meta.env.VITE_LIVE_SCORE_SOURCE !== 'cricketdata'
export const CRICKET_PULSE_ORIGIN = 'https://cricketpulse.live'
export const LIVE_REFRESH_MS = 65_000
