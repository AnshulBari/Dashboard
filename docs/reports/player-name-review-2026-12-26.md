# Player name and identity review - 26 December 2026

The review confirms professional names for Gautam Gambhir and Sachin Tendulkar and seven scoped legacy alias links. Two legacy clusters remain unresolved. Existing composite identities remain blocked from automatic renaming. No database records were changed by this audit.

## Display names and search aliases

| Catalog name | Published professional name | Published full name | Trusted identity |
| --- | --- | --- | --- |
| G Gambhir | Gautam Gambhir | Gautam Gambhir | ICC 3478 / Cricbuzz 308; India; 1981-10-14 |
| SR Tendulkar | Sachin Tendulkar | Sachin Ramesh Tendulkar | ICC 2962 / Cricbuzz 25; India; 1973-04-24 |

Use the professional name in UI. Preserve initials, legal names and historical names as search aliases. Do not manufacture expanded names from initials or substitute portrait metadata for identity proof. Arjun Tendulkar (Cricbuzz 13747, born 1999-09-24) is a separate player.

## Reviewed legacy clusters

| Catalog aliases | Decision | Canonical UUID | Main evidence |
| --- | --- | --- | --- |
| S Arora / Salil Arora | Link to Salil Arora | `42906222-bdbe-4dc8-a9e6-26263c580cab` | ICC 73152, DOB 2002-11-07, India; source and original team/date context agree |
| Mohammad Yousuf / Yousuf Youhana | Link to Mohammad Yousuf | `f92bafe7-22ba-43ef-b863-c563f4368354` | ICC 3311, DOB 1974-08-27, Pakistan; source and original team/date context agree |
| SC Williams / Sean Williams | Link to Sean Williams | `92fd2644-8d43-44bc-bcce-dacd70c9f6b0` | ICC 3682, DOB 1986-09-26, Zimbabwe; source and original team/date context agree |
| JA Davies / JD Davies | Link to Joel Davies | `b7779e1a-284e-4a51-aca3-84530bd66323` | ICC 90695, DOB 2003-09-28, Australia; source and original team/date context agree |
| Mohammad Nawaz / Mohammad Nawaz (3) | Link to Mohammad Nawaz | `3d97a031-6547-41ff-9866-ab882fd561fd` | ICC 57935, DOB 1994-03-21, Pakistan; source and original team/date context agree |
| SR Taylor / Steven Ryan Taylor | Link to Steven Taylor | `69282592-f29f-47a0-b186-04b89b91bfb1` | ICC 10154, DOB 1993-11-09, United States of America; source and original team/date context agree |
| Navdeep Saini / NA Saini | Link to Navdeep Saini | `9d78a600-e921-4a1b-a6c5-0392be4b9742` | ICC 64448, DOB 1992-11-23, India; source and original team/date context agree |
| U Dorji / Ugyen Dorji | Hold | Preserve both UUIDs | Two published Ugyen Dorji identities exist. Catalog rows share a provider ID without DOB; the initials row spans 2019 and 2026 and may itself combine records. Exact per-match registry identifiers are absent from players.cricsheet_id. Neither merge nor automatic source-name fill is safe. |
| Abdul Majid / Abdul Majid Abbasi | Hold | Preserve both UUIDs | Abdul Majid and Abdul Majid Abbasi have separate Cricsheet register identifiers/ESPN IDs. Both catalog DOBs were materialized from the same provider, so DOB agreement is circular. Bahrain has a distinct Abdul Majid Malik too. Official catalog confirms Abbasi and Malik identities, but does not independently establish which person owns the older Abdul Majid scorecards. Hold until original match registry is verified. |

Every reviewed pair has zero identical batting `(match_id, innings_id)` rows and zero identical bowling rows. This rules out a straightforward duplicate-row collision, but does not establish identity: namesakes can have disjoint matches. Source-backed identity evidence is required in addition.

Canonical targets preserve existing data-bearing catalog identities. They are routing identities, not instructions to delete or rewrite raw player records. Recent/tournament queries may union their reviewed scorecards, while repeated published career snapshots must be selected once rather than summed.

## Evidence and caveats

- [Official ICC player catalog](https://assets-icc.sportz.io/cricket/v2/player) supplies professional and full names, DOB and nationality. Its date strings use month/day/year. Stored DOB copied from this source is not an independent confirmation of an earlier source match.
- [Gautam Gambhir published profile](https://www.cricbuzz.com/profiles/308/gautam-gambhir) and [Sachin Tendulkar published profile](https://www.cricbuzz.com/profiles/25/sachin-tendulkar) agree with their official ICC identities.
- [Official IPL Salil Arora profile](https://www.iplt20.com/players/ad11199e-4338-4465-9e80-695739df1bd9/salil-arora/stats?timeline=career) identifies SRH, DOB 2002-11-07 and debut 2026. [His published match timeline](https://www.cricbuzz.com/profiles/15418/salil-arora) begins 2026-03-28 and includes 2026-05-27, matching the split 10+1 catalog innings. Cricsheet also has Sanyam Arora under another S Arora identifier; the approval covers these two SRH UUIDs only.
- [Official Cricket Australia Joel Davies profile](https://www.cricket.com.au/players/CA%3A2276/joel-davies) confirms Australia, DOB 2003-09-28 and T20I debut 2026-06-17. ICC 90695 gives professional Joel Davies / full Joel Derek Davies; its cached complete T20I record has eight matches, matching the disjoint three JA and five JD cards. Preserve JA Davies as a historical alias, not a proposed middle name.
- [Contemporaneous Yousuf Youhana biography](https://i.imgci.com/link_to_database/ARCHIVE/CRICKET_NEWS/2001/JUL/447362_WISDEN_03JUL2001.html) and [current Mohammad Yousuf profile](https://www.cricbuzz.com/profiles/34/MohammadYousuf) agree on Pakistan and DOB 1974-08-27. [CricketArchive](https://www.cricketarchive.com/Archive/Players/6/6438/6438.html) records the September 2005 name change. Original card timelines split around that event.
- Sean Williams and Steven Taylor are source-confirmed full/initial name pairs with Zimbabwe/USA identities. SC Williams also belongs to Stuart Williams, and SR Taylor also belongs to Stafanie Taylor. Neither initials string is a globally unique alias.
- Mohammad Nawaz (3) is the Cricsheet disambiguated unique name for the Pakistan player bound to ICC 57935 / Cricbuzz 8367, DOB 1994-03-21. Remove the suffix in display only for this verified identity.
- Navdeep Amarjeet Saini / NA Saini / Navdeep Saini are explicitly bound by official ICC 64448, published DOB/country and the source register. The isolated NA Saini card belongs to Rajasthan Royals in 2023, matching the known player.
- [Older Ugyen Dorji profile](https://www.espncricinfo.com/cricketers/ugyen-dorji-542370) confirms DOB 1980-11-22. Official ICC catalog also contains another Bhutan Ugyen Dorji born 2007-10-05. Sharing Cricbuzz 1486297 without DOB is unsafe; the older initials row may itself mix eras.
- Abdul Majid and Abdul Majid Abbasi have distinct source register identifiers. ICC 64556 gives Abdul Majid / Abdul Majid Abbasi born 1993-09-07, while ICC 75142 is Abdul Majid Malik born 1992-02-13. The older catalog card owner cannot yet be independently assigned. Both UUIDs remain blocked.
- [Cricsheet register](https://github.com/cricsheet/register/blob/master/data/people.csv) is corroboration. Its names table has a known Jamie/Craig Overton error, and no original Cricsheet identifier is stored on the nine reviewed catalog groups. Do not use names.csv or portrait crosswalks as sole merge authority.

## Broad name-fill policy

Existing validated source records can improve names without thousands of new profile requests: use queue/source professional `source_name` for display and retain published full/legal names from career records/cached profiles as aliases. Require exact reviewed identity or full-name/initials compatibility plus published DOB/country and existing trusted source ID; an ambiguous alias must not overwrite another identity.

The machine-readable reference blocks 25 UUIDs: 21 inherited `hold_composite` identities plus the four Ugyen/Abdul UUIDs above. It includes exact UUID scopes, source IDs, evidence URLs, original scorecard team/date context and overlap counts for all seven approved links.

Validation: JSON parses; all aliases and canonical targets are distinct valid UUIDs; all approved-link IDs are absent from the blocked set; every inherited hold is preserved. This audit uses read-only database queries and targeted public identity lookups. It does not modify career totals, scorecards, impact formulas or deployed behavior.
