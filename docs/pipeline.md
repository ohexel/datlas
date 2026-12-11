# Pipeline: operation, checks and measurements

Bund → Länder → Kreise → Gemeinden with three themes: the current 24-hour DWD
ICON-D2-RUC forecast with the Destatis population of 31 Dec 2025 (temperature),
employment per Gemeinde from the Statistik der Bundesagentur für Arbeit
([below](#second-theme-employment)) and employees by sector per Kreis and Land
([below](#third-theme-sectors)). Each theme is drawn on the boundaries of its
own reference date ([below](#geography-per-reference-date)). Sources and licences:
[data-sources.md](data-sources.md). Measured numbers: [facts.md](facts.md).
Installation and day-to-day operation: [runbook.md](runbook.md).

## Run it

```bash
# once: ICON grid and cells, three VG250 versions, Destatis Gemeinde lists,
# Zensus, hierarchy, population, bridge
uv run --env-file .env python -m src.run_static

# per forecast run, by hand (UTC label; DWD keeps runs for about 24 hours)
uv run --env-file .env python -m src.run_forecast \
  --run-time "$(date -u -d '3 hours ago' +%Y%m%dT%H00)"
```

`run_static` runs the Dagster job `static`. On an empty database it downloads
the DWD ICON grid file (201 MB) and builds everything from it; it needs
`ZENSUS2022_TOKEN` only when the Zensus files are not yet present locally. It
is safe to repeat: a geography version that already exists from the same VG250
file is left unchanged (a different file needs a new `geography_version`);
population and the bridge are rebuilt. The bridge is built for the forecast
geography only.

`run_forecast` materializes the Dagster job `forecast` once per lead time (the
four raw DWD GRIB fields, written only to files, plus the aggregation to cells
and Gemeinden), skipping lead times that are already complete, then
`forecast_publish`.

In operation, two sensors do this without anyone starting it (both off until
switched on in the Dagster UI):

- `dwd_forecast_availability_sensor` checks DWD every five minutes between :30
  and :59 of each hour and starts `forecast` partitions whose four fields are
  published: newest runs and newest lead times first, at most ten new runs per
  check, at most five attempts per partition. A partition counts as done when
  every Gemeinde has both values for its lead time.
- `forecast_publish_sensor` asks the database every minute for the newest run
  with all 25 lead times for every Gemeinde and starts `forecast_publish` for
  it once (retried up to five attempts). An older complete run is not
  published again; the newest one supersedes it.

## Data flow

| Step | Object | Notes |
| --- | --- | --- |
| Grid | `raw.icon_grid_source`, `raw.icon_grid_vertex`, `raw.icon_grid_cell_vertex` | the DWD grid file as decoded: 272,089 vertices, 542,040 cells |
| Cells | `normalized.icon_cell` | every cell as a triangle in EPSG:3035 with its area; cells failing validation go to `normalized.icon_geometry_rejected` |
| Bridge | `normalized.icon_cell_gemeinde_bridge` | intersection area and `fraction_of_gemeinde` for every cell and Gemeinde they share, versioned by geography and grid; its cells are the cells of a forecast |
| Cell forecast | `normalized.forecast_run`, `normalized.icon_cell_value` | one row per run (geography version, grid) and one row per run, lead hour and cell: temperature and shade apparent temperature (`normalized.calculate_apparent_temperature_shade_c`); lead-time label and valid time are derived from the lead hour |
| Gemeinde forecast | `normalized.gemeinde_forecast` | area-weighted from cells |
| Serving | `analytical.current_{gemeinde,kreis,land,bund}_forecast_25h`, `analytical.current_{gemeinde,kreis,land,bund}_summary` | newest run with every Gemeinde × 25 lead times; the summaries hold the 24-hour maximum (`max_`) and minimum (`min_`) of each measure with its time (one rule for all four levels: highest or lowest value, earliest time on a tie) |

Kreis, Land and Bund values are served twice: weighted by Gemeinde area (equal
to direct area weighting, because Gemeinden partition their Kreis in VG250)
and weighted by population: the Destatis update of 31 Dec 2025 on the forecast
geography (status `destatis_update`, ADR 022). A Gemeinde without a value
(population NULL) would contribute no population weight; its population is
never treated as zero. Today every Gemeinde has one. The serving views contain
measurements only (ADR 007).

## Retention

- **Rows:** the newest complete run and the complete run before it are kept,
  plus a newer run while it is still loading (`normalized.prune_forecast`,
  applied on publish). A run keeps the geography version it started on; once
  the forecast version has a complete run, runs of every other version are
  deleted.
- **GRIB files:** a file goes, with its download sidecar and any directory
  left empty, only when its run is older than the rolling window
  (`FORECAST_RETENTION_HOURS`, default and maximum 24) and no longer in
  `normalized.forecast_run` (ADR 021). Applied on publish, right after the
  rows; by hand:
  `uv run --env-file .env python -m src.retention.grib_files [--apply]`
  (without `--apply` it only reports).

## Checks and thresholds

| # | Check | Rule | Severity |
| --- | --- | --- | --- |
| – | `icon_cell_geometry_quality` | the grid file has 272,089 vertices and 542,040 cells; every cell becomes a valid triangle in EPSG:3035; none rejected | error |
| – | `vg250_source_contract`, `zensus2022_population_source_contract` | the raw files (VG250: every version) match their pinned SHA-256 and feature or row counts | error |
| 1 | `key_coverage` | on `vg250-2022-12-31`: every Land/Kreis/Gemeinde key exists in VG250 and Zensus; unincorporated areas without census record listed, non-blocking | error |
| 2 | `hierarchy_integrity` | what foreign keys cannot guarantee: no Kreis without Gemeinden, no Land without Kreise, a Gemeinde's Land equals its Kreis's Land, VG250 key parts agree, Σ Gemeinde area = Kreis area within 1e-9 (relative) | error |
| 3 | `source_totals` | Σ normalized Gemeinde population = published Kreis and Land totals, exactly; published Germany total − Σ Länder = the documented 8,258, exactly | error |
| 4 | `bridge_coverage` | forecast geography: Σ intersection / Gemeinde area within [0.999, 1] for every Gemeinde | error |
| 5 | `forecast_completeness` | the served run (complete by definition: every Gemeinde × 25 lead times) is the newest loaded run of any geography version; a newer run that never completed fails it, e.g. after a failed download or a partition refused because a model field has missing values (NaN) | warning |
| 6 | `forecast_plausibility` | current run, Gemeinden and cells: no NULLs; temperature −50…+50 °C; apparent temperature −70…+60 °C | error |

Check 7, a comparison of Berlin with its 542 planning areas, was removed with
the separation from the capstone (ADR 021); the numbering of the other checks
is kept.

**Check 3.** Kreis and Land totals in Zensus 2022 total population are
published without Cell Key perturbation and match the Gemeinde sums exactly,
so the tolerance there is 0. The published Germany total (82,719,540) exceeds
the sum of the Länder (82,711,282) by 8,258. Destatis' *Qualitätsbericht
Zensus 2022* (published 20/11/2024; section 1.1 "Grundgesamtheit", section 7.2
"Statistikinterne Kohärenz") counts Bundeswehr, police and foreign-service
staff working abroad, with their families living there, as part of the
population and states that register-based results contain them at Bund
level. The report does not give their number, so the 8,258 is consistent with
that definition but not confirmed against a published figure. Because the
extracts are pinned by SHA-256, the check expects exactly this difference:
any other value means the source changed and fails the check. Population
weights in the roll-ups no longer use Zensus (ADR 022): the Bund population in
`current_bund_forecast_25h` is the Destatis update, 83,467,117 on 31 Dec 2025.

## Geography per reference date

Every value is stored and drawn on the boundaries that held on its own
reference date ([ADR 022](adr/022-geography-per-reference-date.md)).
`GEOGRAPHY_VERSIONS` in `src/ingestion/contract.py` lists each VG250 version
with the reference dates it was verified for; `geography_for(date)` picks the
version and refuses a date outside every range (`GeographyNotVerified`).

| Version | Verified for | Used by |
| --- | --- | --- |
| `vg250-2022-12-31` | 15.05.2022 | Zensus 2022 and checks 1–3 (not on the map) |
| `vg250-2025-12-31` | 01.01.–31.12.2025 | employment (30.06.2025), sector quarters of 2025 |
| `vg250-2026-01-01` | 01.01.–30.09.2026 | temperature (`FORECAST_GEOGRAPHY_VERSION`), sector quarters from 31.03.2026 |

The Destatis Gemeinde lists of each quarter-end (`raw.destatis_gv`, asset
`raw/destatis_gv` in the job `static`) back these ranges. The 30.09.2026 list
also gives the population of the forecast geography
(`normalized.refresh_population_update`).

| # | Check | Rule | Severity |
| --- | --- | --- | --- |
| 16 | `geography_matches_destatis` | for every version, the Destatis lists inside its range have exactly its Gemeinde and Kreis keys, and no Kreis's cadastral area changes by 0.5 km² or more between them; the end of the range is a loaded list | error |
| 17 | `population_update_totals` | forecast geography: every Gemeinde has a Destatis population; per Land, Σ Gemeinden = Σ of all Gemeinde rows of the list (the list has no Land totals) | error |
| 18 | `forecast_geography_verified` | the served run is on `FORECAST_GEOGRAPHY_VERSION`, and its last valid date is inside that version's verified range; past the range a newer territorial change is possible but not shown by any loaded list | warning |

How to add a version or extend a range when a new Destatis quarter or VG250
edition appears: [runbook.md](runbook.md#a-new-destatis-quarter-or-vg250-edition).

## Map

A static page in `web/germany-dashboard/`. MapLibre GL JS 4.7.1 and PMTiles
3.2.1 are loaded from jsDelivr with pinned versions and Subresource Integrity
hashes; there is no basemap and no API key.

The publish job writes the data files after every publish (asset
`web/germany_dashboard`). By hand:

```bash
# export (and build the boundary tiles on first use), then preview locally
uv run --env-file .env python -m src.export_germany_dashboard --serve
# -> http://127.0.0.1:8766/
```

| File in `web/germany-dashboard/data/` | Content | Rebuilt |
| --- | --- | --- |
| `<geography_version>.pmtiles`, today `vg250-2025-12-31.pmtiles` and `vg250-2026-01-01.pmtiles` | Land, Kreis and Gemeinde outlines of one geography version, zoom 4-10, property `key` = regional key only; one file per version a theme uses | once per geography version, or with `--rebuild-tiles` (needs `tippecanoe`) |
| `sectors.json` | schema 2, newest quarter: `geography_version` and `tiles` of the quarter; per Kreis, Land and Germany the sector values of `analytical.current_sectors` (null where not published, with `status`; `basis` for Land groups; `quality_note`) and the region's name, type and parent key. Not written when the sector data is not loaded | every export |
| `employment.json` | schema 2, newest BA reference date: `geography_version` and `tiles` of that date; per region `jobs_ratio` with `jobs_ratio_status`, employees at place of work and of residence, commuters in and out, establishments (null where not published, with `status`), name, type and parent keys. Not written when the BA data is not loaded; the page then offers the temperature theme only | every export |
| `values.json` | schema 3, current complete run: `geography_version`, `tiles`, `population_reference_date`; per region the 24-hour maximum and minimum of shade apparent temperature and air temperature with its lead hour (an index into `valid_times_berlin`; read from the `current_*_summary` views), residents, names. Keys are descriptive, e.g. `max_apparent_temperature_shade_population_weighted_c`, `min_temperature_c` | every export |

Generated files are git-ignored. The page joins values to outlines with
MapLibre feature-state (`promoteId: "key"`), so tiles are never rebuilt per
run. It adds one map source per tiles file named in a loaded JSON; switching
theme shows the layers of that theme's source, so each theme is drawn on the
boundaries of its own date (today Hanau is its own Kreis under Industrie and
Temperatur, part of the Main-Kinzig-Kreis under Beschäftigung). It fetches the JSON files with `cache: "no-cache"`, so a browser asks the
server on every page load and gets new data as soon as it is on the host; a
page that stays open shows new data after a reload.

**What it shows.** All user-facing text is German. Three themes share the page
(switch "Thema"); this paragraph describes the temperature theme, the other two
are described [below](#second-theme-employment). The temperature page title is
"Deutschland: Höchst- und Tiefsttemperaturen über die nächsten 24 Stunden".
A choropleth of the highest or lowest shade apparent temperature over the
next 24 hours at Land, Kreis or Gemeinde level (radio buttons, keyboard
operable). A switch chooses Höchstwerte or Tiefstwerte. Kreis and Land values
switch between area- and population-weighted roll-ups. Hover or click shows
name, parents, the extreme with its time (Europe/Berlin), the extreme air
temperature and residents; a click pins the region (the way to read a value
on a touch screen). Residents are labelled with their date ("Einwohner am
31.12.2025"). The forecast run time is in the header. The local preview
is `src/preview_server.py` (Range requests, which PMTiles needs).

**Colour scale.** Fixed and continuous, cool to warm: violet at -20 °C, dark
blue at -13 °C, blue at -7 °C, light blue at 0 °C, pale blue at 8 °C, pale
yellow at 16 °C, orange at 22 °C, red at 30 °C (ColorBrewer RdYlBu, reversed,
neutral moved to 16 °C, extended to violet at the cold end; values outside the
range take the end colours). It is the same on every day and for all three
levels, so a cold day (0-10 °C) is blue, never orange or red, and a colour
always means the same temperature. The legend shows only the part of the scale
the map uses: the range of the displayed values (level, weighting, Höchst- or
Tiefstwerte) plus 2 °C, rounded outward to whole 5 °C, at least 10 °C wide; it
changes with those switches, the colours do not. No warning classes are drawn
(ADR 007).

**Theme order.** Industrie, Beschäftigung, Temperatur; the page opens with
Industrie (Kreis level), or with Temperatur when `data/sectors.json` is
missing. A link with `#beschaeftigung` or `#temperatur` opens that theme.

**Upload.** Copying `web/germany-dashboard/` (including `data/`) to the web
host is not part of the pipeline. The host must answer HTTP Range requests for
the `.pmtiles` file; www.ohexel.com and ohexel.com both do (tested 2026-11-09:
`206 Partial Content` for first, middle and suffix ranges, no content
encoding), and both answer a revalidation of an unchanged JSON file with
`304 Not Modified` (tested 2026-11-25). The page loads tiles from its own
origin; the host sends no CORS headers, so the tiles cannot be loaded from a
page on another domain. For a new run only `data/values.json` changes; for a
new BA vintage or quarter, `data/employment.json` or `data/sectors.json`, and
a new tiles file when its date falls under a geography version not yet used.
A tiles file no JSON names any more can be removed from the host.

## Aggregation

The cell-to-Gemeinde aggregation runs in SQL
(`normalized.refresh_forecast_partition`). A numpy version was measured
against it during development and removed afterwards; the measured comparison
is in [facts.md](facts.md#sql-vs-python-aggregation) and
[ADR 018](adr/018-sql-aggregation-and-cell-storage.md).

## Things to know

- Every job applies the idempotent schema files in `sql/` first, starting with
  `sql/base_schema.sql`, so a forecast run applies them once per lead time.
  This is simple and safe; it is why no separate install step exists.
- Building the bridge analyzes `normalized.icon_cell` and `normalized.gemeinde`
  first. On a new database both are loaded seconds before; without statistics
  the spatial join took 8.5 instead of 2 minutes.
- Building the boundary tiles needs `tippecanoe`, once per geography version
  (the Dagster image installs it).
- The serving views compute on read; a query takes about 1.6 to 2.7 seconds.
- `icon_cell_gemeinde_bridge_cell_idx` lists the cells of a geography version
  and supports the bridge's foreign key to the cells.
- Per-cell values are stored for the two retained runs so that check 6 can run
  on them (about 180 MB per run when freshly written). If storage becomes an issue, the trade-off has to
  be revisited and that check redesigned first (ADR 018).

## Second theme: employment

Employees subject to social insurance by place of residence and place of
work, commuters and establishments, from the BA *Gemeindedaten* (yearly,
30 June; sources: [data-sources.md](data-sources.md#ba-gemeindedaten-employment)).
Decisions: [ADR 019](adr/019-indicator-model-and-ba-gemeindedaten.md).

```bash
# after run_static (needs the hierarchy): download, load and check one vintage
uv run --env-file .env python -m src.run_employment            # newest known: 2025-06-30
uv run --env-file .env python -m src.run_employment --reference-date 2026-06-30
```

`run_employment` runs the Dagster job `employment`; it is safe to repeat (raw
rows and indicator values of the reference date are replaced).
`ba_gemeindedaten_release_sensor` (off by default) sends one HEAD request a
day for the vintage after the newest one loaded and starts the job when the
file is published. A vintage not yet in the contract loads if its structure
matches; its key-coverage check then fails until its territorial changes are
reviewed and added to `src/ingestion/contract.py`.

| Step | Object | Notes |
| --- | --- | --- |
| Raw | `raw.ba_gemeindedaten` | both data sheets as delivered; `column_01` … `column_13` = BA column numbers; `*` = suppressed |
| Catalogue | `normalized.indicator_source`, `normalized.indicator` | source citation, terms, update cycle; 13 indicators with label, unit, source column and whether they add up across levels |
| Values | `normalized.indicator_value` | one row per geography version, level, region, indicator and reference date; `value_status` = `value`, `suppressed` or `not_reported` (with `status_reason`); Kreis, Land and Germany are the BA's published rows; a Kreis with one Gemeinde takes its Gemeinde row |
| Serving | `analytical.current_employment` | newest reference date, one row per region and level: employees at place of work and of residence, commuters in and out, establishments, each with its status, and `jobs_ratio` = workplace / residence (own calculation) with `jobs_ratio_status` |

| # | Check | Rule | Severity |
| --- | --- | --- | --- |
| 8 | `ba_source_contract` | both sheets: 16 Länder, one Germany and one unassigned row, values only digits or `*`, `*` only in Gemeinde rows; a pinned vintage also its checksum and row counts | error |
| 9 | `ba_column_identities` | every row: residence = men + women; Germans + foreigners ≤ residence; commuters in ≤ workplace − same place; commuters out ≤ residence − same place | error |
| 10 | `ba_key_coverage` | BA Gemeinde keys against the geography of the reference date: only the unincorporated areas and the exceptions listed in the contract for this vintage; every Kreis and Land matched; no rows of the date under another version | error |
| 11 | `ba_source_totals` | additive indicators: Σ Gemeinden = Kreis exactly where nothing is suppressed, ≤ Kreis where something is; Σ Kreise = Land; Σ Länder + unassigned row = Germany | error |

**Example query.** The ten Kreise with the most jobs per employed resident:

```sql
SELECT region_name, employees_workplace, employees_residence,
       ROUND(jobs_ratio::numeric, 2) AS jobs_ratio
FROM analytical.current_employment
WHERE level = 'krs'
ORDER BY jobs_ratio DESC
LIMIT 10;
```

**On the map.** Theme "Beschäftigung" (link `#beschaeftigung`). The colour is
`jobs_ratio` on a fixed logarithmic scale (ColorBrewer PuOr, ¼ to 4, 1 in the
middle; orange: more employed residents than jobs, purple: more jobs). Two
greys: values suppressed by the BA, and regions the BA does not report. The
details show the published values as delivered, the ratio marked as own
calculation; the footer cites the BA and links its statistics homepage, as
the terms of use ask.

## Third theme: sectors

Employees subject to social insurance at place of work by sector, quarterly,
from two BA products (sources:
[data-sources.md](data-sources.md#ba-sector-data-regionalreport-and-wz-booklets);
decisions: [ADR 020](adr/020-sector-data-kreis-groups-and-land-divisions.md)):

- **Kreise:** *Regionalreport über Beschäftigte*, one file per Kreis: WZ
  sections and three manufacturing groups, among them "Metall- und
  Elektroindustrie sowie Stahlindustrie" (WZ 24–30, 32, 33).
- **Länder and Germany:** *Beschäftigte nach Wirtschaftszweigen*: every WZ
  division, so motor vehicles (29), mechanical engineering (28), chemicals
  (20) and steel (24.1) exactly.
- **No Gemeinden:** the BA publishes no sector figures per Gemeinde. At Kreis
  level the four industries exist only inside their groups.

```bash
# after run_static (needs the hierarchy): download, load and check one quarter
uv run --env-file .env python -m src.run_sectors                         # newest known: 2026-03-31
uv run --env-file .env python -m src.run_sectors --file-date 2026-06-30
```

`run_sectors` runs the Dagster job `sectors`: the 17 WZ booklets for the
quarter and for a year earlier, then one Regionalreport per Kreis of the
quarter's geography (`geography_for(file date)`, so 401 Kreise from 2026), one
request at a time with a 3 s pause (434 files, about 22 minutes for a new
quarter; at most 600 requests per run; files on disk are not downloaded again
and all are kept). Every file is checked against the structural contract
before it is kept; one bad file stops the run. `ba_sectors_release_sensor`
(off by default) sends two HEAD requests a day for the next quarter.

**When the BA throttles.** The BA limits the volume of requests: HTTP 429
("too many requests") is answered with waits of 1, 5 and 15 minutes (or the
server's `Retry-After`); if it persists, a cool-down of at least an hour is
written to `data/raw/germany/ba_rate_limit.json`, which every download and
the sensor respect before sending anything. `run_sectors` then stops with
exit status 2 and a message like "312 of 400 Kreis files for 2026-03-31 are
on disk … Run the same command again after 2026-11-14T23:05+01:00". Running
it again later continues with the missing files. To copy the files from
another checkout instead, put them under `data/raw/germany/ba_regionalreport/`
and `data/raw/germany/ba_wz_heft/` with the same names: they are checked like
downloads and not requested again.

| Step | Object | Notes |
| --- | --- | --- |
| Raw | `raw.ba_regionalreport`, `raw.ba_wz_heft` | as delivered; Regionalreport tables 2.1 and 2.3, one row per table row and quarter; WZ sheet "SVB - Tabelle I", columns 1–11 as text array |
| Values | `normalized.indicator_value` | Kreise: 23 indicators of table 2.3 for every quarter (newest file wins), each quarter on the geography of its date; Länder and Germany: WZ total, 88 divisions, 24.1, "keine Angabe"; every value with a status; the BA sign `x` ("Nachweis ist nicht sinnvoll", e.g. Hanau before 2026) is stored as `not_reported` |
| Derived | `normalized.indicator_sum_component` | which WZ divisions make up each group at Land level (`wz_sum_*`, own calculations) |
| Quality notes | `normalized.indicator_quality_note` | reviewed gaps between a Land and its Kreise, with their cause, from the contract; shown on the map; empty today |
| Continuity | `normalized.kreis_continuity` | per Kreis, whether its territory is the same in two geography versions: decided on the Destatis cadastral areas of the last list of the older and the first of the newer version (change < 0.5 km² and < 0.1 %); the VG250 polygon difference is kept as information |
| Serving | `analytical.current_sectors` | newest quarter per Kreis, Land and Germany: total, manufacturing, the three groups (with `<group>_basis` at Land level: `sum_of_divisions` or `sum_of_kreise`), the share of metal, electrical and steel, the same group a year earlier (status `territory_changed`, with a note, where the Kreis's territory changed since; today Hanau and Main-Kinzig), the four divisions (Land and Germany; `not_published_at_level` for Kreise), `quality_note` |

| # | Check | Rule | Severity |
| --- | --- | --- | --- |
| 12 | `ba_sector_source_contract` | one complete Regionalreport per Kreis (all rows of table 2.3, five quarters); Land totals equal across the Kreis files of a Land; one WZ booklet per Land and Germany with the total and the four divisions | error |
| 13 | `ba_sector_identities` | per Kreis and quarter: total = sections + unassigned; C = its three groups; N = without temporary agency work + temporary agency work; B–F and G–U = their sections; exact, or bounded where a part is suppressed | error |
| 14 | `ba_sector_source_totals` | Σ Kreise = Land; Land totals and groups of the Regionalreport = WZ booklet; WZ divisions + "keine Angabe" = total; Germany = Σ Länder + employees not assignable to a Land (≤ 0.01 %, equal to the Gemeindedaten's unassigned row where both have the date); Kreis totals = Gemeindedaten employees at place of work; reviewed discrepancies accepted only at their documented size (none listed today) | error |
| 15 | `ba_sector_key_coverage` | all Kreise of the quarter's geography (401 since 2026), 16 Länder and Germany have a total for the newest quarter; Kreise withheld for a territorial change are listed | error |

**Example query.** Kreise with the highest share of metal, electrical and
steel:

```sql
SELECT region_name, metal_electrical_steel, employees_total,
       ROUND(100 * metal_electrical_steel_share::numeric, 1) AS share_percent
FROM analytical.current_sectors
WHERE level = 'krs' AND metal_electrical_steel_share_status = 'value'
ORDER BY metal_electrical_steel_share DESC
LIMIT 10;
```

**On the map.** Theme "Industrie" (link `#industrie`), Kreis and Land level:
the share of metal, electrical and steel on a fixed scale from 0 to 40 %
(ColorBrewer Greens). Values the BA hides are grey with "von der BA
geheimgehalten"; a Land sum with a hidden part reads "nicht berechenbar:
Teilwerte von der BA geheimgehalten". Kreis details list the groups and say
that the four industries are published only for Länder; Land details add
them. A reviewed quality note appears with its Kreis, and so does the note
that the previous-year comparison is withheld after a territorial change.

## Decisions

[ADR 014](adr/014-equal-area-projection-for-germany.md) equal-area projection ·
[ADR 015](adr/015-rollup-weighting.md) roll-up weighting ·
[ADR 016](adr/016-map-pmtiles-and-json-values.md) map: PMTiles and JSON ·
[ADR 017](adr/017-zensus-2022-population-and-source-checks.md) Zensus and source
checks · [ADR 018](adr/018-sql-aggregation-and-cell-storage.md) SQL aggregation
and cell storage · [ADR 019](adr/019-indicator-model-and-ba-gemeindedaten.md)
indicator model and BA Gemeindedaten ·
[ADR 020](adr/020-sector-data-kreis-groups-and-land-divisions.md) sector data ·
[ADR 021](adr/021-separation-from-the-capstone.md) separation from the capstone ·
[ADR 022](adr/022-geography-per-reference-date.md) geography per reference date.
