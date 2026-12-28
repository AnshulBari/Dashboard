import type { RecentCoverage } from './api'

export function recentCoverageText(coverage?: RecentCoverage | null): {
  summary: string
  warning: string | null
  caveat: string
} {
  if (!coverage || coverage.status === 'unavailable') {
    return {
      summary: 'Recent match coverage has not been verified.',
      warning: coverage?.message || 'Coverage unavailable: a source index is needed to check this period.',
      caveat: coverage?.caveat || 'Totals reflect available scorecards and may omit played matches.',
    }
  }
  const matches = coverage.source_indexed_matches.toLocaleString()
  const cards = coverage.complete_scorecard_matches.toLocaleString()
  const noPlay = coverage.no_play_matches
  return {
    summary: `Based on ${matches} indexed ${coverage.source_indexed_matches === 1 ? 'match' : 'matches'}: ${cards} complete ${coverage.complete_scorecard_matches === 1 ? 'scorecard' : 'scorecards'}${noPlay ? `, ${noPlay.toLocaleString()} without play` : ''}.`,
    warning: coverage.status === 'partial' ? coverage.message : null,
    caveat: coverage.caveat,
  }
}
