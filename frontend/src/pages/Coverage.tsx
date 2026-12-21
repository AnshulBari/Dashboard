import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchJson } from '@/lib/api'
import ErrorCard from '@/components/ui/ErrorCard'
import { Skeleton, SkeletonTable } from '@/components/ui/Skeleton'
import PageHeader from '@/components/PageHeader'

const NUMERIC_HEADINGS = new Set(['Catalog', 'With scorecards', 'Audited source', 'Missing from inventory', 'Edition', 'Scorecards', 'Reference matches', 'Shortfall', 'Year'])

interface Counts { catalog_matches: number; scorecards_available: number; source_matches: number; source_missing: number }
interface Report {
  source_checked_at: string; source_note: string; scope: string; notice: string
  total_matches: number; source_matches: number
  checks: { batting_totals_mismatch: number; bowling_totals_mismatch: number }
  formats: (Counts & { format: string; first_match: string; latest_match: string })[]
  years: (Counts & { format: string; year: string })[]
  tournaments: { name: string; format: string; season: string; catalog_matches: number; scorecards_available: number; expected_statistical_matches: number | null; scorecard_gap: number | null; status: string }[]
  importable_missing: { source_id: string; format: string; date: string; competition: string }[]
}

export default function Coverage() {
  const [format, setFormat] = useState('All')
  const query = useQuery({ queryKey: ['catalog', 'coverage'], queryFn: () => fetchJson<Report>('/catalog/coverage'), staleTime: 5 * 60 * 1000 })
  const report = query.data
  return <div className="space-y-5">
    <PageHeader title="Data coverage" filter={false} subtitle="What the catalog contains, what the source provides, and what remains incomplete." />
    {query.isError ? <ErrorCard message="Coverage report unavailable" onRetry={() => query.refetch()} /> : !report ? <CoverageSkeleton /> : <>
      <section className="card-solid p-5 space-y-3">
        <h2 className="section-title">{report.total_matches.toLocaleString()} catalog matches</h2>
        <p className="text-sm text-gray-400">Compared with {report.source_matches.toLocaleString()} published source matches in the audited scope: {report.scope}.</p>
        <p className="text-xs text-gray-400">Inventory checked {new Date(report.source_checked_at).toLocaleDateString()}. {report.source_note}</p>
        <p className="text-xs text-gray-400">{report.notice}</p>
        <p className="text-xs text-gray-400">“Missing from inventory” means an audited source file can be imported. A tournament shortfall can also include source-withheld or unavailable matches. Later catalog releases can exceed the dated inventory.</p>
        <div className="flex flex-wrap gap-3 text-xs"><a className="text-brand-400 underline" href="https://cricsheet.org/coverage/" target="_blank" rel="noopener noreferrer">Source coverage</a><a className="text-brand-400 underline" href="https://cricsheet.org/missing/" target="_blank" rel="noopener noreferrer">Source missing matches</a></div>
      </section>
      <section className="card-solid p-4 space-y-4">
        <h2 className="section-title">Formats</h2>
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Coverage by format"><table className="table coverage-table"><thead><tr>{['Format', 'Catalog', 'With scorecards', 'Audited source', 'Missing from inventory', 'Date range'].map(x => <th className={NUMERIC_HEADINGS.has(x) ? "p-3 text-right" : "p-3 text-left"} key={x}>{x}</th>)}</tr></thead><tbody>{report.formats.map(row => <tr className="border-t" key={row.format}><td className="p-3">{row.format === 'T20' ? 'IPL' : row.format}</td><td className="p-3 text-right font-mono">{row.catalog_matches.toLocaleString()}</td><td className="p-3 text-right font-mono">{row.scorecards_available.toLocaleString()}</td><td className="p-3 text-right font-mono">{row.source_matches.toLocaleString()}</td><td className="p-3 text-right font-mono">{row.source_missing}</td><td className="p-3 whitespace-nowrap">{row.first_match} – {row.latest_match}</td></tr>)}</tbody></table></div>
      </section>
      <section className="card-solid p-4 space-y-3"><h2 className="section-title">Major tournament editions</h2><p className="text-xs text-gray-400">World Cup expected counts use the checked-in statistical reference; abandoned fixtures without play are distinguished from statistical matches. Other editions remain unverified against a complete fixture list. World Test Championship entries cover finals only.</p>
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Tournament edition coverage"><table className="table coverage-table"><thead><tr>{['Tournament', 'Edition', 'Scorecards', 'Reference matches', 'Shortfall', 'Assessment'].map(x=><th className={NUMERIC_HEADINGS.has(x) ? "p-3 text-right" : "p-3 text-left"} key={x}>{x}</th>)}</tr></thead><tbody>{report.tournaments.map(row=><tr className="border-t" key={`${row.name}-${row.season}`}><td className="p-3">{row.name}</td><td className="p-3 text-right font-mono">{row.season}</td><td className="p-3 text-right font-mono">{row.scorecards_available}</td><td className="p-3 text-right font-mono">{row.expected_statistical_matches ?? 'Unknown'}</td><td className="p-3 text-right font-mono">{row.scorecard_gap ?? 'Unknown'}</td><td className="p-3">{row.status === 'partial' ? 'Partial scorecards' : row.status === 'reference_count_met' ? 'Reference count met' : 'Not independently verified'}</td></tr>)}</tbody></table></div>
      </section>
      <section className="card-solid p-4 space-y-4"><div className="flex flex-wrap items-center justify-between gap-3"><h2 className="section-title">Coverage by year</h2><select aria-label="Coverage format" className="form-select" value={format} onChange={e=>setFormat(e.target.value)}>{['All','ODI','T20I','Test','T20'].map(value=><option key={value} value={value}>{value === 'T20' ? 'IPL' : value}</option>)}</select></div><div className="max-h-96 overflow-auto" tabIndex={0} role="region" aria-label="Coverage by year, scroll for more years"><table className="table coverage-table"><thead><tr>{['Year','Format','Catalog','With scorecards','Audited source','Missing from inventory'].map(x=><th className={NUMERIC_HEADINGS.has(x) ? "p-3 text-right" : "p-3 text-left"} key={x}>{x}</th>)}</tr></thead><tbody>{report.years.filter(row=>format==='All'||row.format===format).map(row=><tr className="border-t" key={`${row.format}-${row.year}`}><td className="p-3 text-right font-mono">{row.year}</td><td className="p-3">{row.format}</td><td className="p-3 text-right font-mono">{row.catalog_matches}</td><td className="p-3 text-right font-mono">{row.scorecards_available}</td><td className="p-3 text-right font-mono">{row.source_matches}</td><td className="p-3 text-right font-mono">{row.source_missing}</td></tr>)}</tbody></table></div></section>
      <section className="card-solid p-5 space-y-2"><h2 className="section-title">Reconciliation and backfill queue</h2><p className="text-sm text-gray-400">{report.importable_missing.length ? `${report.importable_missing.length} audited source matches need import or scorecard review.` : 'No missing imports were found in the audited source inventory. Remaining gaps need additional source data.'}</p><p className="text-xs text-gray-400">Innings requiring totals review: {report.checks.batting_totals_mismatch} batting, {report.checks.bowling_totals_mismatch} bowling. These checks compare card components and recorded extras with the innings total; they do not certify full career or tournament coverage.</p></section>
    </>}
  </div>
}

function CoverageSkeleton() {
  return <div className="space-y-5" role="status" aria-label="Loading coverage report">
    <section className="card-solid p-5 space-y-4" aria-hidden="true">
      <Skeleton className="h-6 w-56" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-4/5" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-2/3" />
    </section>
    <SkeletonTable rows={4} columns={6} />
    <SkeletonTable rows={8} columns={6} />
  </div>
}
