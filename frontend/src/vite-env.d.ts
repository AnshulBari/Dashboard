/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL: string
  readonly VITE_LIVE_SCORE_SOURCE?: 'cricketpulse' | 'cricketdata'
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
