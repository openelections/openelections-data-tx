# 2026 November 3 Texas general — precinct-level results

Verification of `2026/counties/20261103__tx__general__*__precinct.csv` against the
SOS County by County Canvass (`2026/20261103__tx__general__county.csv`), using
`python-parsers/compare_2026_general_county.py`.

## Summary

Precinct files summed to county level and compared with the canvass, after the
name fixes below: 164 precinct files, 10,362 candidate totals compared, 9,999 match
(96.5%). 32 counties still differ. The 90 counties without a precinct file are not
compared. Sources on hand but not parsed: Foard, Grimes, King and Wilbarger (rotated
canvass scans), Val Verde (Custom Table scan), Borden (hand grid), Angelina (OCR
Custom Table by polling location). Stephens' source is the March primary, so it has
no general file.

### Added December 23, 2026

34 counties: Armstrong, Bailey, Bexar, Coryell, Dimmit, Fannin, Garza, Gonzales,
Hardeman, Hunt, Jefferson, Johnson, Kaufman, La Salle, Lampasas, Lavaca, Loving,
Marion, Midland, Milam, Mills, Montgomery, Nueces, Panola, Pecos, Polk, Rains, Rusk,
Sabine, San Patricio, Victoria, Ward, Williamson, Young. 26 match the canvass in full. In the
other 8 the precinct file follows the county's report:

| County | Candidate | Precinct file | Canvass |
|---|---|---|---|
| Hunt | Avery Ayers (W) / Edward Earl Giles (W) | 21 / 19 | 7 / 2 |
| Kaufman | Ken Paxton | 30,176 | 30,177 |
| Lampasas | Arturo Espinosa (W), Lt. Governor | 1 | 0 |
| Loving | Pat Dixon / Kyle Hawkins | 2 / 42 | 3 / 52 |
| Nueces | Zul Mohamed (W) / Jade Simmons (W) | 3 / 12 | 12 / 3 |
| Panola | April Farris | 6,602 | 6,603 |
| Sabine | Nate Sheets | 3,639 | 3,667 |
| Ward | Pat Dixon / Bo French / Chari Kelly | 45 / 1,799 / 623 | 42 / 1,796 / 638 |

Source limits: Milam has totals only (no vote types). Rains' report covers 10 of 11
polling places, though its totals match the canvass. Rains, Milam, Sabine and Lampasas
print 0 registered voters. Garza's report lacks absentee votes in many races of
precincts 1-5, but still matches the canvass.

## Fixed

Candidate-name repairs, applied to the CSVs and in `clean_candidate()` in
`python-parsers/general_2026.py` (called by `write_rows`, so rebuilds keep them).
Vote totals were unaffected.

| County | Was | Now |
|---|---|---|
| Smith | `Don Huffines 619 40.27% I`, `Bryan Hughes 624 41.16% I`, `Jacob Putman Total Votes Cast` (text glued to name) | name only |
| Smith | Shehia Faizi | Shehla Faizi |
| Aransas | Austin R. Kelley | Austin R. Kelly |
| San Jacinto | Scott Goleman | Scott Golemon |
| Trinity | Don Huffiness | Don Huffines |
| Collingsworth | Riley Rodriguez | Riley Rodriquez (the spelling the canvass and other counties use) |
| Medina | V. Alonzo | V. Alonzo Echavarria-Garza |
| Medina | Echavarria-Garza Shehla Faizi (wrapped name, 19 rows) | Shehla Faizi |

Smith, Aransas, Medina and San Jacinto now match the canvass in full.

## Source-vs-canvass discrepancies

### Source gaps: precinct total below the canvass

Not yet checked against the source files; causes are inferred from the pattern.

| County | Rows off | Pattern |
|---|---|---|
| Leon | 57 of 57 | About 43% short (Paxton 3,233 vs 5,709). The source PDF is early voting only (no election-day column), and PCT 14 is cut off after 18 races. Known and by design. |
| Fisher | 26 | About 45% short (Patrick 582 vs 1,067). |
| Lynn | 55 of 56 | About 11% short (Paxton 1,447 vs 1,625). |
| Mitchell | 8 | About 26% short, in the judicial races (Blacklock -402, Sullivan -406). |
| Somervell | 3 | About 22% short, Court of Appeals races (Harris -832, Farris -770). |
| Kleberg | 1 | District Judge 105: Pulcher 4,673 vs 5,064 (-391). |
| Nolan | 2 | Court of Appeals 15-2: Field -86, Baker -11. |

### Precinct total above the canvass

| County | Discrepancy |
|---|---|
| Childress | U.S. House 13: Jackson 1,437 vs 312 (+1,125), Nair 248 vs 64 (+184). Looks like a different or double-counted contest. |
| Madison | AG Middleton and Chief Justice Blacklock each +900 (round number; likely an OCR or transcription slip). |
| Cass | Court of Appeals 15-2: Field 8,563 and Baker 2,182 in the precinct file, 0 in the canvass. Huffines +300, Patrick +50, Jinghpaw Majoishingra (W) 0 vs 1. |
| Hutchinson | Chief Justice Blacklock +100 (5,043 vs 4,943). |
| Trinity | Lt. Governor Goodwin +100 (1,263 vs 1,163); Cristo -1, Ellis -3, Mack (W) +1. |
| Hood | 49 rows, mostly small (Paxton +34, Talarico +8); write-ins largest (Avery Ayers (W) 60 vs 9). |
| Galveston, Gregg, Parker | 3 rows each, all write-ins (Ayers, Giles, Espinosa). Parker's Ayers 57 vs 18, Galveston's Giles 46 vs 4, Gregg's Giles 19 vs 4. Suggests write-ins attributed to the wrong candidate or race. |

### Small drifts (about -1 to -15 per candidate)

- Collin: 60 rows, net -441 (Talarico -15, Paxton -6).
- Terrell: 22 rows, net -46, mostly -2 each.
- Winkler: 22 rows, -1 each.
- Kenedy: 8 rows, up to -5 (Patrick, Middleton).
- Collingsworth: 8 rows, up to -12 (Kelly) and -72 (Brister).
- Henderson: 3 rows, -1 each.
- Dickens: 1 row, -1 (Hall (W)).

Consistent with OCR digit errors in the scanned counties, or with precincts and
late or provisional ballots missing from the precinct files (likelier for Collin,
Terrell and Winkler).


### Taylor — U.S. Senate write-ins (Simmons / Mohamed)

The precinct file matches the county's source PDF
(`2026 Taylor County, TX precinct-level results.pdf`) but not the canvass:

| Candidate | Source PDF / precinct file | Canvass |
|---|---|---|
| Jade Simmons (W) | 7 | 0 |
| Zul Mohamed (W) | 0 | 7 |

The PDF text layer shows Simmons with 1 vote in each of precincts 106, 205, 304 and
306, 2 in 307 and 1 in 404 (7 total); Mohamed is 0 in every precinct. Taylor's PDF
lists Simmons first, then Mohamed; the other counties checked list Mohamed first.
The two names appear to be swapped between Taylor's county report and the state
canvass. It is not known which side is correct. The precinct file is left as
published by the county. Resolving it needs Taylor County's elections office or
the official canvass record. No other race is affected (the 7 votes belong to one
of the two write-ins either way).
