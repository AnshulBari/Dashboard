# Career Impact audit — 2026-12-24

This is a frozen-data comparison, not an optimizer targeting famous players or a desired count above 90.

Source revision: `2026-12-23T21:03:37.273856+00:00`. Input fingerprint: `e9c053a40495b92b06771b2cec24fc760f27c48d879e83341108effac66a4aba`.

The population contains **5,628 people / 8,770 format records** after provider-ID deduplication. Collapsed 12 duplicate owners and 23 overlapping format records; held 0 identity components.

## Baseline and selected structural candidate

Selected scenario: `adaptive_012_broad_quality_gate`. Numerical parameters remain explicit design choices, not statistically established optima.

| Verified international careers | v3 | Candidate |
| --- | --- | --- |
| total | 5072 | 5072 |
| rated | 4369 | 4369 |
| unrated | 703 | 703 |
| mean | 45.4377 | 45.3594 |
| median | 43.97 | 43.87 |
| standard_deviation_population | 14.8388 | 14.8348 |
| at_least_80 | 62 | 65 |
| at_least_90 | 2 | 2 |
| at_least_95 | 0 | 1 |
| rounded_100 | 0 | 0 |

Standard deviation uses the population denominator; percentiles use linear interpolation (R-7). Unknown ratings stay outside score moments and inside total/unrated counts.

| Percentile | v3 | Candidate |
| --- | --- | --- |
| 10 | 28.33 | 28.29 |
| 25 | 33.99 | 33.97 |
| 50 | 43.97 | 43.87 |
| 75 | 55.39 | 55.28 |
| 90 | 66.546 | 66.29 |
| 99 | 81.6824 | 81.6264 |

## Format comparison

| Format | Rated v3 | Mean v3 | Mean candidate | 90+ v3 | 90+ candidate | 95+ candidate |
| --- | --- | --- | --- | --- | --- | --- |
| Test | 1017 | 45.3179 | 45.2454 | 8 | 8 | 0 |
| ODI | 1810 | 45.5737 | 45.4889 | 2 | 1 | 0 |
| T20I | 3678 | 46.1466 | 46.067 | 4 | 5 | 1 |
| T20 | 649 | 45.3349 | 45.2471 | 0 | 0 | 0 |

## Catalog-role cohorts

These labels are metadata diagnostics, not validated genuine-allrounder ground truth. The scoring formula does not read role labels. Wicketkeeping/fielding value is not recorded.

| Catalog role | Rated v3 | Mean v3 | Mean candidate | Mean change |
| --- | --- | --- | --- | --- |
| batting | 2034 | 39.5177 | 39.4603 | -0.0574 |
| bowling | 851 | 51.1342 | 51.0672 | -0.0671 |
| allrounder | 1475 | 50.3646 | 50.2505 | -0.1141 |
| unknown | 9 | 37.2589 | 37.2533 | -0.0056 |

## Whole-population sensitivity grid

One-factor changes are evaluated separately from combined structural candidates. Output-scale trials include each format and discipline separately. No ratio or scale is selected by fitting named-player scores.

| Scenario | Mean | 80+ | 90+ | 95+ | Mean change | Lost ratings |
| --- | --- | --- | --- | --- | --- | --- |
| baseline_current_v3 | 45.4377 | 62 | 2 | 0 | 0.0 | 0 |
| quality_85 | 46.974 | 69 | 2 | 0 | 1.5363 | 0 |
| quality_75 | 43.9056 | 60 | 1 | 0 | -1.5321 | 0 |
| quality_90 | 48.513 | 85 | 2 | 0 | 3.0753 | 0 |
| scales_all_075 | 46.3591 | 86 | 5 | 0 | 0.9214 | 0 |
| scales_all_125 | 44.8018 | 50 | 1 | 0 | -0.6359 | 0 |
| scales_all_150 | 44.3344 | 35 | 1 | 0 | -1.1033 | 0 |
| scale_batting_125 | 45.2082 | 59 | 2 | 0 | -0.2295 | 0 |
| scale_bowling_125 | 45.0324 | 54 | 1 | 0 | -0.4053 | 0 |
| adaptive_008_smooth | 45.3342 | 63 | 2 | 1 | -0.1035 | 0 |
| adaptive_012_smooth | 45.3386 | 64 | 2 | 1 | -0.0991 | 0 |
| adaptive_016_smooth | 45.3428 | 65 | 2 | 1 | -0.0949 | 0 |
| smooth_evidence_only | 45.4377 | 62 | 2 | 0 | -0.0 | 0 |
| smooth_discipline_windows | 45.4377 | 62 | 2 | 0 | -0.0 | 0 |
| bowling_prior_18 | 44.9668 | 48 | 1 | 0 | -0.4709 | 0 |
| batting_prior_18 | 46.0302 | 62 | 2 | 0 | 0.5925 | 0 |
| adaptive_012_lower_quality_gate | 45.3507 | 65 | 2 | 1 | -0.087 | 0 |
| adaptive_012_broad_quality_gate | 45.3594 | 65 | 2 | 1 | -0.0783 | 0 |
| adaptive_008_available_weighted | 45.3342 | 63 | 2 | 1 | -0.1035 | 0 |
| adaptive_012_available_weighted | 45.3386 | 64 | 2 | 1 | -0.0991 | 0 |
| scale_test_batting_075 | 45.5 | 63 | 2 | 0 | 0.0623 | 0 |
| scale_test_batting_125 | 45.3933 | 61 | 2 | 0 | -0.0444 | 0 |
| scale_test_batting_150 | 45.3602 | 60 | 2 | 0 | -0.0775 | 0 |
| scale_test_bowling_075 | 45.4898 | 63 | 2 | 0 | 0.0521 | 0 |
| scale_test_bowling_125 | 45.3995 | 61 | 2 | 0 | -0.0382 | 0 |
| scale_test_bowling_150 | 45.3704 | 61 | 2 | 0 | -0.0673 | 0 |
| scale_odi_batting_075 | 45.5177 | 63 | 2 | 0 | 0.0799 | 0 |
| scale_odi_batting_125 | 45.3826 | 62 | 2 | 0 | -0.0551 | 0 |
| scale_odi_batting_150 | 45.3415 | 60 | 2 | 0 | -0.0962 | 0 |
| scale_odi_bowling_075 | 45.5735 | 65 | 3 | 0 | 0.1358 | 0 |
| scale_odi_bowling_125 | 45.3418 | 61 | 2 | 0 | -0.0959 | 0 |
| scale_odi_bowling_150 | 45.2698 | 59 | 2 | 0 | -0.1679 | 0 |
| scale_t20i_batting_075 | 45.6347 | 64 | 2 | 0 | 0.197 | 0 |
| scale_t20i_batting_125 | 45.3076 | 62 | 2 | 0 | -0.1301 | 0 |
| scale_t20i_batting_150 | 45.2172 | 61 | 2 | 0 | -0.2206 | 0 |
| scale_t20i_bowling_075 | 45.8352 | 80 | 4 | 0 | 0.3975 | 0 |
| scale_t20i_bowling_125 | 45.1665 | 55 | 1 | 0 | -0.2712 | 0 |
| scale_t20i_bowling_150 | 44.9693 | 47 | 1 | 0 | -0.4684 | 0 |
| scale_t20_batting_075 | 45.4377 | 62 | 2 | 0 | -0.0 | 0 |
| scale_t20_batting_125 | 45.4377 | 62 | 2 | 0 | -0.0 | 0 |
| scale_t20_batting_150 | 45.4377 | 62 | 2 | 0 | -0.0 | 0 |
| scale_t20_bowling_075 | 45.4377 | 62 | 2 | 0 | -0.0 | 0 |
| scale_t20_bowling_125 | 45.4377 | 62 | 2 | 0 | -0.0 | 0 |
| scale_t20_bowling_150 | 45.4377 | 62 | 2 | 0 | -0.0 | 0 |

## Requested historical controls

All 21 unique requested people are retained; Wasim Akram is counted once under bowling. Three absent historical players are audit-only controls and never enter population denominators. A dagger marks incomplete core evidence: that numeric score is not a complete-career comparison.

| Player | Group | v3 | Candidate | Coverage |
| --- | --- | --- | --- | --- |
| Sachin Tendulkar | batting | 88.15 | 87.71 | verified_core_complete |
| Virat Kohli | batting | 88.97 | 88.97 | verified_core_complete |
| Kumar Sangakkara | batting | 81.16 | 81.16 | verified_core_complete |
| Brian Lara | batting | 81.56 | 81.52 | verified_core_complete |
| Ricky Ponting | batting | 82.8 | 82.77 | verified_core_complete |
| Wasim Akram | bowling | 86.16 | 85.97 | verified_core_complete |
| Muttiah Muralitharan | bowling | 86.56 | 86.52 | verified_core_complete |
| Shane Warne | bowling | 80.64 | 80.5 | verified_core_complete |
| Glenn McGrath | bowling | 88.57 | 88.55 | verified_core_complete |
| Jasprit Bumrah | bowling | 83.55 | 83.53 | verified_core_complete |
| Jacques Kallis | allrounder | 83.85 | 86.62 | verified_core_complete |
| Garfield Sobers † | allrounder | 42.32 | 42.32 | verified_core_incomplete |
| Imran Khan † | allrounder | 80.89 | 81.0 | verified_core_incomplete |
| Shakib Al Hasan | allrounder | 75.46 | 78.19 | verified_core_complete |
| Ravindra Jadeja | allrounder | 64.01 | 65.32 | verified_core_complete |
| Ben Stokes | allrounder | 65.49 | 67.0 | verified_core_complete |
| MS Dhoni | special | 75.17 | 75.17 | verified_core_complete |
| AB de Villiers | special | 83.33 | 83.29 | verified_core_complete |
| Chris Gayle | special | 74.83 | 75.44 | verified_core_complete |
| Sunil Gavaskar † | special | 32.61 | 32.61 | verified_core_incomplete |
| Lasith Malinga | special | 72.23 | 72.18 | verified_core_complete |

## Coverage, era and interpretation limits

The post-2000 catalog is a selected population, not all cricketers in history. Full-career summaries recover years/opponents for catalog members but do not remove membership bias. Fixed references do not adjust for opposition strength; associate and Full Member performances must not be read as context-adjusted greatness.

True debut-year eras are unavailable in the stored source metadata. The JSON includes explicitly labelled last-source-appearance cohorts with unknown-date counts; these are neither debut eras nor retirement claims.

The historical control crosscheck found incomplete/disagreeing old balls data. Unverified Test BF remains unknown; no career strike rate is manufactured. Missing-metric reweighting remains a sensitivity scenario because hiding an observed weak metric can raise a rating.

| Missing-BF scenario | Paired format records | Increased | Decreased | Largest increase |
| --- | --- | --- | --- | --- |
| adaptive_008_available_weighted | 6609 | 2014 | 1528 | 14.94 |
| adaptive_012_available_weighted | 6609 | 2016 | 1529 | 14.94 |

Full machine-readable distributions, source-coverage counts, role/primary cross-tabs, contribution percentiles and model configurations: [impact-calibration-2026-12-24.json.gz](impact-calibration-2026-12-24.json.gz).

![Population distribution and same-player comparison](impact-calibration-2026-12-24.svg)

See [structural review](../impact-method-review.md) for the v3 switch counterexamples and bounded Model C proof. Era/opposition adjustment, source completeness and keeping/fielding remain future work rather than invented model inputs.
