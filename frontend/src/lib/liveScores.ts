// The free embedded feed is independent of the optional, metered backend API.
// Set VITE_LIVE_SCORE_SOURCE=cricketdata to use native scorecards instead.
export const USE_CRICKET_PULSE = import.meta.env?.VITE_LIVE_SCORE_SOURCE !== 'cricketdata'
export const CRICKET_PULSE_ORIGIN = 'https://cricketpulse.live'
export const LIVE_REFRESH_MS = 65_000
// The provider can render scores and open chosen match links, but cannot
// navigate the host page, submit forms, or start downloads.
export const CRICKET_PULSE_SANDBOX = 'allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox'

export function liveEmbedHeight(event: Pick<MessageEvent, 'origin' | 'source' | 'data'>, frameWindow: MessageEventSource | null): number | null {
  if (!frameWindow || event.origin !== CRICKET_PULSE_ORIGIN || event.source !== frameWindow) return null
  const data = event.data
  return data?.type === 'cpl-embed-height' && typeof data.height === 'number'
    && Number.isFinite(data.height) && data.height >= 100 && data.height <= 4_000
    ? Math.ceil(data.height) : null
}
