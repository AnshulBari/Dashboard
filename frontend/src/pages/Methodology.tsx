import { Link } from 'react-router-dom'
import PageHeader from '@/components/PageHeader'

export default function Methodology() {
  return <div className="space-y-5 methodology-page">
    <PageHeader title="How the numbers work" subtitle="Understand the scope, evidence and limitations behind Crease’s analysis." filter={false} />
    <section className="card-solid p-6 space-y-3" id="impact">
      <h2>Player impact · 0–100</h2>
      <p>Impact estimates scorecard contribution and efficiency. Batting uses runs per innings, average and strike rate. Bowling uses wickets per innings, wicket-taking rate and economy. Weights vary by format, and small samples are discounted.</p>
      <p>The stronger discipline leads the rating; a meaningful second discipline adds a limited bonus. At least three innings with usable scorecard data are required. Full Member and associate cohorts are benchmarked separately before search or pagination.</p>
      <ul><li><strong>Recent performers:</strong> the last 18 months, with a 15% blend from the last 90 days when enough recent data exists.</li>
        <li><strong>Career profiles:</strong> available career records, with a 15% blend from the last 18 months when eligible.</li>
        <li><strong>IPL:</strong> one ongoing or latest available season, without a separate recent-form blend.</li></ul>
      <p>Combined international impact is weighted by recorded participation across formats. Ratings are calculated within each scope, so a career rating and an 18-month rating answer different questions.</p>
      <p className="metric-note">Model: scorecard-impact-v2. This is Crease’s estimate, not an ICC ranking or a claim to measure pressure, unrecorded fielding, opposition strength or match-winning probability.</p>
    </section>
    <section className="card-solid p-6 space-y-3" id="momentum">
      <h2>Team momentum · win percentage</h2>
      <p>The dashboard percentage is wins divided by completed catalog matches in the rolling 18-month window, multiplied by 100. Draws, ties, abandoned matches and no-results remain in the denominator. It is a descriptive win rate, not a predicted chance of winning the next match.</p>
      <p>Teams with no usable results are excluded from the dashboard rather than assigned a default strength.</p>
    </section>
    <section className="card-solid p-6 space-y-3" id="conditions">
      <h2>Venue scoring conditions</h2>
      <p>First- and second-innings averages are recorded team totals for the selected format and the matches available in the catalog. The difference describes those matches. It does not adjust for weather, pitch preparation, opposition or shortened games.</p>
      <p>Known spelling variants may be grouped in venue lists for browsing. Each linked profile retains its own recorded match coverage; separate records are not silently added together.</p>
    </section>
    <section className="card-solid p-6 space-y-3">
      <h2>Coverage and freshness</h2>
      <p>Historical records, live scores and official ICC rankings have different sources and refresh schedules. Missing source matches can make catalog totals lower than complete official careers or tournaments. Live feed loading times indicate when Crease checked the provider, not when every match score changed.</p>
      <Link to="/coverage" className="btn-secondary">View coverage & data freshness</Link>
    </section>
  </div>
}
