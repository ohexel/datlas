# ADR 022: Geography per reference date

Status: Accepted (11 Dec 2026). Supersedes the tile part of ADR 016, the
choice of one VG250 vintage for every theme in ADR 017 (Zensus 2022 keeps it),
the pinned territorial exceptions of the 2025 vintage in ADR 019 and the
section "Reviewed source discrepancies become quality notes" of ADR 020 as
applied to Hanau.

## Context

Until v3.0, datlas had one geography: VG250 of 31 Dec 2022, chosen in ADR 017
because all 10,786 Zensus 2022 Gemeinde keys exist in it. Every later theme
reused it. Its 400 Kreis keys also became the download list for the sector
data.

Each source, however, reports on the territory (*Gebietsstand*) of its own
reference date:

- Zensus 2022: 15 May 2022.
- BA Gemeindedaten: 30 June 2025.
- BA Regionalreport and WZ booklets: each quarter-end.
- The forecast: today.

On 1 Jan 2026 Hanau left the Main-Kinzig-Kreis and became kreisfreie Stadt
06415. The BA reported 401 Kreise from 31 Mar 2026. datlas never downloaded
Hanau, because 06415 was not in its 2022 list. The sector check then found
the Kreise of Hessen 47,649 employees short of the Land. The gap was taken
for an error in the BA's figures and pinned as a reviewed discrepancy
(ADR 020); it was datlas's own error. No check compared the list of units with
an official list for the reporting date. Four smaller Kreis boundary changes
since 2022 (Thüringen and Bayern, about 64 km² in all) kept their keys, so no
key check could see them either.

The archives make a better rule possible. BKG keeps every VG250 vintage (1 Jan
and 31 Dec of each year). Destatis publishes a Gemeinde list for each
quarter-end, with keys, cadastral areas and population. VG-Hist dates every
Kreis boundary change; it is used as a reference, not as geometry.

## Decision

### 1. A registry of geography versions with a verified date range

`GEOGRAPHY_VERSIONS` (`src/ingestion/contract.py`) lists each version: its
VG250 contract (URL, size, SHA-256, feature counts), the reference dates for
which it was verified to give the territory, and the evidence.

| Version | Verified for | Evidence |
| --- | --- | --- |
| `vg250-2022-12-31` | 15.05.2022 (Zensus only) | all 10,786 Zensus keys match; VG-Hist: no Kreis change between 15.05. and 31.12.2022 |
| `vg250-2025-12-31` | 01.01.–31.12.2025 | VG250 01.01. and 31.12.2025 identical by key and Kreis area; Destatis 31.12.2025 identical keys; BA 30.06.2025: 10,752 of 10,752 keys match |
| `vg250-2026-01-01` | 01.01.–30.09.2026 | Destatis 31.03., 30.06. and 30.09.2026: identical keys, no Kreis area change above 0.5 km²; 401 Kreise |

A value is stored under the version whose range holds its reference date.
`geography_for(date)` returns that version. For a date outside every range it
raises `GeographyNotVerified` with instructions; nothing is loaded on a
guessed geography. All three versions are built by `run_static` and live side
by side, separated by `geography_version`.

### 2. The Destatis Gemeinde list as a source and a check

The quarterly Destatis lists (`raw.destatis_gv`) are a new source, pinned by
checksum per quarter. The blocking check `geography_matches_destatis`
requires, for every version, that the lists inside its range have exactly its
Gemeinde and Kreis keys, and that no Kreis's cadastral area changes by
0.5 km² or more between those lists. The end of each range must be backed by a
loaded list. A range is extended only after the next list matches.

Areas are compared between Destatis lists, not with VG250: VG250 areas differ
from cadastral areas by up to 18 % (Bremerhaven, water areas).

### 3. Each theme on the geography of its reference date

| Theme | Reference date | Version | Tiles |
| --- | --- | --- | --- |
| Zensus 2022 (source of checks 1–3) | 15.05.2022 | `vg250-2022-12-31` | none, not on the map |
| Employment | 30.06.2025 | `vg250-2025-12-31` | `vg250-2025-12-31.pmtiles` |
| Sectors, 2025 quarters | quarter-ends 2025 | `vg250-2025-12-31` | |
| Sectors, from 31.03.2026 | quarter-ends 2026 | `vg250-2026-01-01` | tiles of the current quarter |
| Temperature | each run | `vg250-2026-01-01` (`FORECAST_GEOGRAPHY_VERSION`) | `vg250-2026-01-01.pmtiles` |

- **Sectors:** the Kreis download list of a quarter comes from
  `geography_for(quarter)`, so Hanau is fetched for 2026. The BA sign `x`
  ("Nachweis ist nicht sinnvoll", Hanau's 2025 quarters) is accepted and
  stored as `not_reported`. Each quarter is refreshed under its own version.
- **Employment:** stored on `vg250-2025-12-31`. A unique index allows one
  version per source and reference date, so a reload replaces the copy on
  another version. The exceptions of the vintage are re-pinned for that
  version: no BA key without geometry, one Gemeinde without a BA row
  (Ammeldingen an der Our, 07232004; to be checked against the next vintage).
- **Temperature:** the forecast describes today, so it uses the newest
  version. A run keeps the version it started on. Once the forecast version
  has a complete run, retention deletes the runs of every other version.
  The warning check `forecast_geography_verified` reports when the served
  run lies past the verified range: until the next Destatis list has been
  checked, a newer territorial change cannot be ruled out.

### 4. Population of the temperature theme: the Destatis update (D1 b)

The population weights and the hover population on `vg250-2026-01-01` come
from the Destatis list of 30.09.2026: the column "Bevölkerung auf Grundlage
des Zensus 2022", the population update (*Fortschreibung*) on 31.12.2025. It
is laid on the same territory, so every key matches; nothing is carried or
shared by area. Status `destatis_update`; a Gemeinde without a row would get
`no_destatis_record`. The check `population_update_totals` requires a value
for every Gemeinde and, per Land, the Gemeinden to add up to all Gemeinde rows
of the list (the list has no Land totals). On the installed data: 10,939
Gemeinden, 83,467,117 people.

Zensus 2022 stays the verified count on its own geography and the source of
checks 1–3; the map no longer shows a Zensus figure.

The alternative (a), Zensus 2022 carried to the 2026 Gemeinden, would have
kept the source ADR 017 names, but needed area shares for three split
Gemeinden and shows people of May 2022. The update is the official current
figure on exact keys; register errors build up until the next census, which
is the price.

### 5. Year-on-year changes across a territorial change are withheld

The BA does not publish the Main-Kinzig-Kreis of 2025 on its 2026 territory,
so no honest comparison with the previous year exists.
`normalized.kreis_continuity` compares each Kreis between the last Destatis
list of the older version and the first list of the newer one. A Kreis that
is new, or whose cadastral area changes by 0.5 km² or more, or by 0.1 % or
more, has changed territory. Its previous-year value gets status
`territory_changed` and the map says why. On the installed data: Hanau
(06415, new) and Main-Kinzig-Kreis (06435, 1,397.33 to 1,321.05 km²).

The plan first compared the VG250 polygons of both versions. That flagged
seven Kreise: survey corrections of up to 0.72 km² differ between VG250
editions even where no boundary moved. The Destatis cadastral areas flag only
the two real changes, so they decide. The polygon difference is kept as
information (`geometry_changed_m2`).

### 6. No pinned discrepancy without an explained cause

The Hessen entry of `SECTOR_SOURCE_DISCREPANCIES` is removed: with Hanau
loaded, the Kreise of Hessen add up to the Land exactly in all five quarters.
The mechanism stays, empty, for real discrepancies in the BA's figures. A gap
between a Land and its Kreise is first tested as a missing or moved unit,
against the Destatis list for the date.

### 7. Map: one tile file per version

The export writes one `<version>.pmtiles` per version a theme uses (today
two, about 13 MB each). Each JSON names its `geography_version` and `tiles`
and carries the names, types and parent keys of its own regions. The page
adds one map source per version; switching theme switches source and layers.
Schemas: `values.json` 3, `employment.json` and `sectors.json` 2.

## Alternatives considered

- **A: keep 2022 everywhere and add Hanau back into Main-Kinzig.** The
  smallest change, but it needs a Hanau download and summing for one case,
  shows every later source on outlines it does not describe, and leaves the
  next change to be found the same way.
- **B: move everything to VG250 01.01.2026.** Less work than C, but it puts
  Zensus 2022 and the 2025 BA figures on 2026 outlines: 2025 values for
  Main-Kinzig would be drawn without Hanau, and merged Gemeinden would show
  values of areas they did not have on the reference date.
- **C (chosen): a geography per reference date.** The only option where
  every theme is drawn on the boundaries its numbers refer to. It costs
  three geographies in the database (about 33,000 Gemeinde rows), two tile
  files and a quarterly check.

## Consequences

- A theme whose reference date lies outside every verified range does not
  load. The fix is in the runbook ("A new Destatis quarter or VG250
  edition"): load the list, extend the range or add a version, rerun.
- The BA releases for 30.06.2026 fall inside the range of
  `vg250-2026-01-01`. The Regionalreport quarter loads without code changes,
  Hanau included. The Gemeindedaten vintage still needs its territorial
  exceptions reviewed and pinned (ADR 019) before its key-coverage check
  passes. The 31.12.2026 Destatis list is needed to extend that version past
  30.09.2026 and to clear the forecast warning.
- Employment and sectors are drawn on different boundaries until both
  reference dates fall into one range; the map explains that each theme
  shows the boundaries of its own date.
- Hanau appears as its own Kreis under Industrie and Temperatur, and inside
  the Main-Kinzig-Kreis under Beschäftigung (30.06.2025).
- The population on the temperature map is a year newer than Zensus and
  changes once a year, with the Q3 Destatis list.
