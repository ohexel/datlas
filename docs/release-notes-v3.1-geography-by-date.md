# v3.1: Geography per reference date

## Summary

v3.1 draws every value on the boundaries that held on its own reference date
([ADR 022](adr/022-geography-per-reference-date.md)). Up to v3.0 every theme
used VG250 of 31 Dec 2022, the geography of Zensus 2022. That list of 400
Kreise was also the download list for the sector data. So Hanau, kreisfreie
Stadt since 1 Jan 2026 (06415), was never fetched, and the Kreise of Hessen
fell 47,649 employees short of the Land on 31 Mar 2026. The gap was taken for
an error in the BA's figures and pinned. It was datlas's own error.

Now each source is loaded on a geography verified for its date and checked
against the official Destatis Gemeinde list for that date. Hanau is its own
Kreis, Hessen adds up exactly, and the pin is gone.

## What is new

- **Three geography versions.** VG250 of 31 Dec 2022 (Zensus only), 31 Dec
  2025 (verified for 2025) and 1 Jan 2026 (verified 1 Jan to 30 Sep 2026,
  401 Kreise). `geography_for(date)` picks the version; a date outside every
  verified range is refused with `GeographyNotVerified`.
- **Destatis Gemeinde lists as a source.** Four quarterly lists (31 Dec 2025
  to 30 Sep 2026), pinned by checksum and kept on disk, since Destatis keeps
  only the newest list of each quarter of the year online. The new blocking
  check `geography_matches_destatis` compares every version with the lists
  of its range: keys and Kreis areas.
- **Each theme on its date.**
  - Employment (30 Jun 2025) on the 2025 boundaries: all BA keys match, one
    Gemeinde has no BA row (Ammeldingen an der Our). The 38 merged Gemeinden
    without a value are gone.
  - Sectors: each quarter on the Kreise of its date, Hanau included from
    31 Mar 2026. The BA sign `x` ("Nachweis ist nicht sinnvoll") is read.
  - Temperature: on the newest boundaries.
- **Population of the temperature theme: the Destatis update.** 31 Dec 2025,
  on the basis of Zensus 2022, from the 30 Sep 2026 list: 83,467,117 people
  in 10,939 Gemeinden, every key exact. New check `population_update_totals`.
  Zensus 2022 stays the verified count on its own geography and the source of
  checks 1–3.
- **Year-on-year change withheld across a territorial change.** Where a
  Kreis's Destatis cadastral area changed between the 2025 and 2026 lists,
  the previous-year sector value gets status `territory_changed`, and the map
  says why. Today this applies to Hanau and the Main-Kinzig-Kreis.
- **Forecast retention across versions.** A run keeps its geography version.
  Once the newest version has a complete run, runs of other versions go. New
  warning check `forecast_geography_verified`: the forecast lies past the
  last verified list.
- **Map: one tile file per version.** `vg250-2025-12-31.pmtiles` for
  Beschäftigung, `vg250-2026-01-01.pmtiles` for Industrie and Temperatur. Each
  JSON names its tiles and its regions. Schemas: `values.json` 3,
  `employment.json` and `sectors.json` 2.
- **Map texts.**
  - "Einwohner am 31.12.2025 (Bevölkerungsfortschreibung auf Grundlage des
    Zensus 2022)".
  - Notes that each theme shows the boundaries of its date.
  - Attribution: BKG 2026 and Destatis; the map shows no Zensus figure.
- **Runbook:** how to pin a new Destatis quarter, extend a range, or add a
  VG250 version when the territory changes.

## Removed

- The Hessen entry in `SECTOR_SOURCE_DISCREPANCIES` and its quality note. The
  mechanism stays, empty, for real discrepancies in the BA's figures.
- The single project geography: no code uses one version for every theme. A
  test enforces this.
- The 2022 cell–Gemeinde bridge and `vg250-2022-12-31.pmtiles`: only the
  forecast geography has a bridge, and no theme is drawn on 2022.

## Verified (11 Dec 2026)

- **Checks:** all 20 asset checks on the installed data. 19 pass;
  `forecast_geography_verified` warns as intended (run valid to 12 Dec 2026,
  boundaries verified to 30 Sep 2026).
- **Sectors:** Hessen adds up exactly in all five quarters; Hanau has
  47,649 employees on 31 Mar 2026.
- **Continuity:** 401 Kreise compared between 2025 and 2026, two changed
  (06415 new; 06435 from 1,397.33 to 1,321.05 km²).
- **Why Destatis areas decide continuity:** a first rule on VG250 polygons
  flagged seven Kreise, because VG250 editions differ by survey corrections
  of up to 0.72 km² even where no boundary moved.
- **Forecast runs** on the 2026 boundaries, 11 Dec 2026:
  - 07:00 UTC: 25 lead hours, about 2 min.
  - 08:00 UTC: end to end with publish and the build of both tile files in
    275 s.
- **Map:** headless Chromium at 1400 and 390 px, all three themes and theme
  switches, no console errors. Hanau is its own Kreis under Industrie and
  Temperatur, and part of the Main-Kinzig-Kreis under Beschäftigung.
- **Tests:** 116 default, 12 database, 10 acceptance (138 in all); all pass.

## Upgrading from v3.0

In place, on the existing database, with the sensors paused:

1. Take a `pg_dump` of the database.
2. `git pull`, then restart Dagster so it loads the new code.
3. `run_static`. It builds the two new versions, loads the Destatis lists,
   the 2026 population and the 2026 bridge. The four lists must be
   downloadable or copied under `data/raw/germany/destatis_gv/`.
4. `run_employment` for 30 Jun 2025, and `run_sectors` for each loaded file
   date. Each date is replaced on its own version, and Hanau's file is
   downloaded.
5. One forecast run (`run_forecast`). Its publish removes the 2022 runs and
   writes the new map files.
6. Optional cleanup:
   - delete the 2022 bridge (`DELETE FROM normalized.icon_cell_gemeinde_bridge
     WHERE geography_version = 'vg250-2022-12-31'`);
   - delete the old tile file from `web/germany-dashboard/data/` and from
     the web host.
7. Switch the sensors on again.

## Next steps

- **January 2027:**
  - load the Destatis list of 31 Dec 2026 and extend the 2026 range (clears
    the forecast warning);
  - the BA releases for 30 Jun 2026: the Regionalreport loads as it is; the
    Gemeindedaten vintage needs its territorial exceptions reviewed.
- **Ammeldingen an der Our (07232004):** check against the next BA vintage
  why it has no BA row.
- **Live publishing** of the map stays on hold until it is resumed.
