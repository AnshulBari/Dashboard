# Full Member identity review — 27 December 2026

Seven previously unsourced, data-bearing profiles have exact reviewed career bindings covering 11 international format summaries. Three other profiles contain different people under one UUID and require a hold pending an audited split. The decisions are in [full-member-career-resolutions-2026-12-27.json](../../data/reference/full-member-career-resolutions-2026-12-27.json).

This review made no database or runtime changes. Normalized fresh provider responses are retained locally in `%TEMP%/crease-full-member-career-profiles/cricbuzz-{id}.json`; they are source replacements for full-format summaries, never additions to partial legacy totals.

## What the inventory means

The enriched inventory contained 152 candidates: 119 resolve to an existing sourced owner, 13 were already held, and 20 were unheld profiles without a verified source. Consequently, metadata-only aliases for prominent players are generally routing/catalog entries, not missing career statistics. For example, empty Wesley Madhevere UUID `7a2f82ad-28bf-43d5-9be3-ec2614330e18` already resolves to the sourced Wessly Madhevere owner `ad0dd2cd-6aa8-4385-a4e9-3f0a71e4e3a2`. No extra snapshot or identity link is needed for that case.

The ten unheld profiles reviewed here are the seven fills and three composites below. The remaining nine South African African Games profiles and Zimbabwe's Rodney Mupfudza are covered by the separate African Games review. Existing blocked identities and 21 inherited composite holds were not relaxed.

## Verified career bindings

| Catalog UUID and name | Published person | Career provider | Formats | Published DOB |
| --- | --- | --- | --- | --- |
| `77d8c038-9b26-4e3e-8e89-8c18b173511b` JRMVB Sanjaya | Vikum Sanjaya | Cricbuzz 12057; ICC 61933 | T20I | 1992-02-10 |
| `cc6dceac-10e5-437b-bc98-0cdb5d6337e8` PC de Silva | Chaturanga de Silva | Cricbuzz 9310; ICC 15500 | ODI, T20I | 1990-01-17 |
| `04a1e068-8193-4e5e-af9a-c2fe54892953` Hassan Nawaz | Hasan Nawaz | Cricbuzz 41113; ICC 97312; PCB 51446 | ODI, T20I | 2002-08-21 |
| `0f93ec98-0871-485d-8d39-3b1f73fc25a2` A van der Merwe | Albert van der Merwe | Cricbuzz 6713; ICC 11926 | ODI | 1979-06-01 |
| `89b36aae-a269-42aa-88c8-c44411dc6490` RA Austin | Ryan Austin | Cricbuzz 1983; ICC 7857 | Test | 1981-11-15 |
| `9c168ef5-63ec-4dff-8520-f4b42e28f837` Sufiyan Muqeem | Sufyan Moqim | Cricbuzz 41169; ICC 97317; PCB 55558 | ODI, T20I | PCB 1999-11-15; provider conflict below |
| `4becacc1-90f1-4323-8cdc-bd47a5f67ad2` A Khan | Amjad Khan | Cricbuzz 1687; ICC 3898 | Test, T20I | 1980-10-14 |

Every binding has an exact original scorecard registry identifier, actual national-team/date context and published person evidence. The reference retains sample raw file paths and SHA-256 hashes. No binding depends solely on portraits, Wikipedia, materialized metadata or `names.csv`.

[Vikum Sanjaya's Cricket Australia profile](https://www.cricket.com.au/players/CA%3A1313/jayasundara-bandara) publishes his full name and birthdate. Original Sri Lanka fixture `1001349`, 17 February 2017, uses `JRMVB Sanjaya = 530b20e3`. Fresh Cricbuzz publishes eight T20Is with the same debut date.

[Chaturanga de Silva's Cricket Australia profile](https://www.cricket.com.au/players/CA%3A1490/chaturanga-de-silva) publishes Pinnaduwage Chaturanga de Silva and DOB 17 January 1990. Original ODI `710291` and T20I `1120293` both bind `PC de Silva = b40ee8a8`. [ICC 15500](https://www.icc-cricket.com/rankings/15500/chaturanga-de-silva) supplies the 25 February 2014 debut and December 2017 endpoint. Cricbuzz 13995, Chathuranga de Silva born 14 March 1987, is a different person and must not be selected.

[PCB 51446](https://www.pcb.com.pk/player-detail.php?action=view_profile&player_id=51446) publishes Hasan Nawaz, DOB 21 August 2002. PCB's [March 2025 tour announcement](https://www.pcb.com.pk/press-release-detail/pakistan-set-for-new-zealand-challenge.html) names him among the uncapped players before the opening T20I. Original T20I `1443549` on 16 March 2025 and ODI `1472528` on 8 August 2025 both use `Hassan Nawaz = 26a8b2fe`, matching the provider's two exact debut dates.

The [Cricket Ireland archive](https://www.cricketarchive.com/CricketIreland/Players/297/297082/297082.html) identifies Albert van der Merwe, DOB 1 June 1979, Ireland ODIs in 2010–2011. Original Ireland ODI `464720` uses `A van der Merwe = a159b802`. Namibia's Adri van der Merwe has a separate registry identifier `02610bad` and DOB 6 June 2002.

The retained [official ICC catalog](https://assets-icc.sportz.io/cricket/v2/player) identifies Ryan Anthony Austin, West Indies, DOB 15 November 1981, as player 7857. Original West Indies Test `401071` on 9 July 2009 uses `RA Austin = 578bb280`, which links ESPN 51194. Another RA Austin register record, `b9824330` / ESPN 51113, is not used.

## Sufyan Moqim: identity established, DOB disagreement retained

[PCB 55558](https://www.pcb.com.pk/player/sufyan-moqim-55558.html) publishes Sufyan Moqim with DOB 15 November 1999. ICC 97317 and Cricbuzz 41169 publish 15 May 2002; that conflicting date is also present in the [official Asian Games athlete record](https://www.ocagames.com/HZ_Info/AG2022-/en/results/cricket/athlete-profile-n2008213-moqim-sufyan.htm).

The same-person binding is independently established by the actual match. PCB's [contemporaneous 3 October 2023 report](https://www.pcb.com.pk/news-detail/fiery-batting-cameo-by-aamir-jamal-takes-pakistan-to-asian-games-semi-finals.html) calls the Pakistan player Sufiyan Muqeem and records his 2-11 against Hong Kong. The Asian Games athlete record uses Sufyan MOQIM for that quarterfinal. Original fixture `1399114` binds `Sufiyan Muqeem = 4277234d`, as does ODI-debut fixture `1432216` on 22 December 2024. These dates exactly match Cricbuzz 41169's published T20I and ODI debuts.

The decision retains the provider's actual DOB for payload verification, records `published_dob_conflict`, and supplies an explicit PCB DOB override of 1999-11-15. It does not claim agreement between the sources. A refresh must preserve that primary-board override.

## Amjad Khan: national-team changes belong to one person

The original England Test `352664` on 6 March 2009, England T20I `352674` on 15 March 2009, and Denmark T20I `1282739` on 15 October 2021 all use `A Khan = e27cff77`. All ten retained matched scorecards use that same registry identifier.

The [Danish Cricket Federation's 2009 annual, page 33](https://cricket.dk/wp-content/uploads/DanskCricket_%C3%85rsskrift_2009.pdf#page=33) describes Amjad Khan's England Test debut and Danish cricket background. Its [Denmark T20 squad announcement](https://cricket.dk/holdet-til-belgien/) also names him. Fresh Cricbuzz 1687 lists England and Denmark, DOB 14 October 1980, one Test and nine T20Is. Multiple national teams alone therefore do not establish a composite.

## Three proven composites

| Catalog UUID | Original registry ownership | Decision |
| --- | --- | --- |
| `9238ccfb-a5e6-4b55-a772-a33e76f30ab7` Rahat Ali | Pakistan `a63775d6`, DOB 1988-09-12; Czechia `3cc13c68`, DOB 1986-01-01 | Hold |
| `50cdcacf-6ddb-4659-a528-3e3e03d383d9` R Sharma | India/IPL Rahul Sharma `5d9a1a73`, DOB 1986-11-30; Singapore Raoul Sharma `2278c4ca`, DOB 2003-10-20 | Hold |
| `d8e230ef-3108-4e44-9594-74f8ef91a84a` Abdul Samad | India IPL `8e514b4c`, DOB 2001-10-28; Pakistan `8e554b6b`, DOB 1998-01-25; Japan `21dbacff`, DOB 1994-01-15 | Hold |

Rahat Ali's Pakistan original fixtures include ODI `562440` and Test `567363`; Czech fixture `1380586` uses a different registry identity. [PCB 23435](https://www.pcb.com.pk/player-detail.php?action=view_profile&player_id=23435) and [Cricket Australia](https://www.cricket.com.au/players/CA%3A1524/rahat-ali) confirm the Pakistan left-arm bowler and both debut dates. ICC 78526 and Cricbuzz 46391 separately identify the Czech right-arm bowler.

R Sharma's IPL fixture `419120` and India T20I `518954` use the Rahul identifier, while Singapore fixture `1418182` uses the Raoul identifier. [Team Singapore](https://www.teamsingapore.sg/athletes/raoul-sharma) identifies Raoul as a young player from its U19 pathway, and the [Singapore Cricket Association](https://scores.cricketsingapore.com/SingaporeCricketAssoc/viewPlayer.do?clubId=7683&playerId=1083315) independently identifies him. The retained ICC and Cricbuzz catalogs publish their distinct DOBs. Hong Kong's Rahul Sharma is another person and is not supported by this catalog's original match context.

Abdul Samad's three identities occur in IPL `1216532`, Pakistan T20I `1443549` and Japan T20I `1431120`. The [official IPL profile](https://www.iplt20.com/players/f7f8217f-56b7-43b5-893a-129e45e3d4be/abdul-samad/stats?timeline=2020) gives the Indian player's birthdate and IPL debut. [PCB 40822](https://www.pcb.com.pk/player-detail.php?action=view_profile&player_id=40822) gives the Pakistan player's birthdate. ICC 106838 and the [Japan Cricket Association records](https://www.cricket.or.jp/en/records) identify the Japan player separately.

These are holds, not merge approvals. A later split requires a reviewed migration preserving every original foreign key and distinguishing original player registry identifiers. A single provider snapshot cannot repair mixed ownership.

## Validation

The reference has ten unique target UUIDs. All seven fill candidates exactly match the fresh normalized payload's source, provider ID, published name, DOB and country. All 11 requested formats exist in those validated responses. Each retained raw scorecard hash was checked. None of the seven fills intersects the pre-existing name blocklist, and this review authorizes no removal of inherited holds.

