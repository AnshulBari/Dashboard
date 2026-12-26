# Published player names rollout — 26 December 2026

The reviewed migration applied 5,354 verified name records, changing 5,323 displayed names. It preserves professional/common names separately from legal names and keeps original catalog abbreviations searchable. Seven explicitly reviewed identity links now consolidate legacy duplicate profiles. No new identity is inferred from a surname, initials, portrait or shared provider ID.

389 entries had no verified queue binding; 25 IDs are blocked for further identity review. These were excluded from automatic source-name filling. The seven reviewed alias entries share the canonical owner's name after application. No missing full-career formats needed to be copied.

The transaction was backed up under ignored `data/processed`. Before/after checks confirmed:

| Invariant | Before and after |
| --- | ---: |
| Original player rows | 5,768 |
| Original batting scorecard rows | 156,488 |
| Batting scorecard runs | 3,293,084 |
| Batting scorecard balls | 4,151,877 |
| Original bowling scorecard rows | 106,149 |
| Bowling scorecard wickets | 119,004 |
| Bowling scorecard balls | 4,130,749 |
| Published career format rows | 8,494 |
| Sum of stored published career runs, before canonical read deduplication | 4,322,605 |
| Sum of stored published career wickets, before canonical read deduplication | 152,914 |

Local API checks confirmed Gautam Gambhir (10,324 international runs), Sachin Tendulkar (34,357 international runs), and canonical redirects for Yousuf Youhana/Mohammad Yousuf and Sean Williams. Their existing Career Impact arithmetic is unchanged.

Validation includes source-binding and DOB rejection, ambiguous namesakes, held identities, cycles, compatibility before migration, canonical career source precedence, overlapping/disjoint recent innings, IPL/tournament grouping and team labels, scorecard/dismissal names, profile URL preservation, refresh scheduling, health monitoring, cache invalidation, and idempotent name/alias persistence. The broad active backend suite passed 526 tests; a subsequently added alias-refresh/health regression also passes. All 39 frontend tests and the TypeScript/Vite production build pass.

Local real-browser checks passed at 393×852 and 1440×900: 16 search/profile scenarios, no JavaScript errors, no profile-page horizontal overflow, and preservation of `?format=ODI#career` when old Sean Williams and Salil Arora URLs redirect. Search covers Gambhir's initials and full name, Sachin's initials/legal name, Yousuf's former name, and Arjun Tendulkar remaining a different person. Production verification is recorded after deployment.
