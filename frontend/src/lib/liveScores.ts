// The free embedded feed is independent of the optional, metered backend API.
// Set VITE_LIVE_SCORE_SOURCE=cricketdata to use native scorecards instead.
export const USE_CRICKET_PULSE = import.meta.env.VITE_LIVE_SCORE_SOURCE !== 'cricketdata'
export const CRICKET_PULSE_ORIGIN = 'https://cricketpulse.live'
export const LIVE_REFRESH_MS = 65_000

// Cricket Pulse Live's International Men's teams. Women's and domestic sides
// have separate IDs. The feed follows one team; opponents can include associates.
export const CRICKET_PULSE_TEAMS = [
  { id: '46', name: 'Afghanistan' },
  { id: '36', name: 'Australia' },
  { id: '37', name: 'Bangladesh' },
  { id: '38', name: 'England' },
  { id: '10', name: 'India' },
  { id: '100', name: 'Ireland' },
  { id: '42', name: 'New Zealand' },
  { id: '1', name: 'Pakistan' },
  { id: '40', name: 'South Africa' },
  { id: '39', name: 'Sri Lanka' },
  { id: '43', name: 'West Indies' },
  { id: '41', name: 'Zimbabwe' },
] as const
