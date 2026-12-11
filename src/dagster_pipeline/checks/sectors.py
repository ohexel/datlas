"""Checks of the sector data against the sources, across levels and against
the BA Gemeindedaten. All evaluate the newest Regionalreport file date; the
Kreise expected for a date are those of the geography verified for it
(ADR 022)."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date

import dagster as dg
from psycopg import Connection

from src.database.connection import database_connection
from src.dagster_pipeline.assets.sectors import (
    NORMALIZED_SECTOR_VALUES_KEY,
    RAW_BA_REGIONALREPORT_KEY,
)
from src.ingestion.contract import (
    BA_REGIONALREPORT_CONTRACT,
    BA_WZ_HEFT_CONTRACT,
    LAND_DIVISIONS,
    MAX_UNASSIGNED_SHARE,
    SECTOR_SOURCE_DISCREPANCIES,
    SectorSourceDiscrepancy,
    geography_for,
)


MAX_LISTED = 50


def _file_date(connection: Connection) -> date:
    row = connection.execute("SELECT MAX(file_date) FROM raw.ba_regionalreport").fetchone()
    if row is None or row[0] is None:
        raise RuntimeError("raw.ba_regionalreport is empty")
    return row[0]


@dg.asset_check(asset=RAW_BA_REGIONALREPORT_KEY, name="ba_sector_source_contract")
def ba_sector_source_contract() -> dg.AssetCheckResult:
    """One complete file per Kreis and per Land; consistent Land rows."""
    contract = BA_REGIONALREPORT_CONTRACT
    rows_per_file = len(contract.sector_rows) * contract.quarters_per_file
    with database_connection(application_name="datlas_sector_check") as connection:
        file_date = _file_date(connection)
        kreise, complete, land_variants = connection.execute(
            """
            WITH per_file AS (
                SELECT kreis_key, COUNT(*) FILTER (WHERE table_name = '2.3') AS rows_23
                FROM raw.ba_regionalreport WHERE file_date = %s GROUP BY kreis_key
            ),
            land AS (
                SELECT left(kreis_key, 2), quarter_date, COUNT(DISTINCT value) AS variants
                FROM raw.ba_regionalreport
                WHERE file_date = %s AND table_name = '2.1'
                  AND region_label LIKE 'Bundesland %%' AND row_code = 'Insgesamt'
                GROUP BY 1, 2
            )
            SELECT (SELECT COUNT(*) FROM per_file),
                   (SELECT COUNT(*) FROM per_file WHERE rows_23 = %s),
                   (SELECT COUNT(*) FROM land WHERE variants > 1)
            """,
            (file_date, file_date, rows_per_file),
        ).fetchone()
        geography = geography_for(file_date).version
        hierarchy = connection.execute(
            "SELECT COUNT(*) FROM normalized.kreis WHERE geography_version = %s",
            (geography,),
        ).fetchone()[0]
        booklets = dict(
            connection.execute(
                """
                SELECT region_key, COUNT(*) FILTER (WHERE wz_code = ANY(%s))
                FROM raw.ba_wz_heft WHERE file_date = %s GROUP BY region_key
                """,
                (["total", *LAND_DIVISIONS], file_date),
            ).fetchall()
        )
    failures = []
    if kreise != hierarchy or complete != hierarchy:
        failures.append(f"{kreise} Kreis files, {complete} complete, {geography} has {hierarchy}")
    if land_variants:
        failures.append(f"{land_variants} Land totals differ between Kreis files of one Land")
    expected_regions = set(BA_WZ_HEFT_CONTRACT.regions.values())
    if set(booklets) != expected_regions:
        failures.append(f"WZ booklets for {sorted(booklets)}, expected {sorted(expected_regions)}")
    incomplete = sorted(k for k, n in booklets.items() if n != 1 + len(LAND_DIVISIONS))
    if incomplete:
        failures.append(f"WZ booklets without total or the four divisions: {incomplete}")
    return dg.AssetCheckResult(
        passed=not failures,
        metadata={
            "file_date": file_date.isoformat(),
            "geography_version": geography,
            "kreis_files": kreise,
            "wz_booklets": len(booklets),
            "failures": failures,
        },
        description=(
            "Every Kreis of the geography verified for the file date has one "
            "Regionalreport with all rows of "
            "table 2.3 for five quarters (the parser already refuses any other "
            "layout); the Land totals in table 2.1 agree between the Kreis files "
            "of a Land; there is a WZ booklet for each Land and Germany with the "
            "total and the four divisions."
        ),
    )


@dg.asset_check(asset=RAW_BA_REGIONALREPORT_KEY, name="ba_sector_identities")
def ba_sector_identities() -> dg.AssetCheckResult:
    """Sections, groups and sector rows of table 2.3 add up."""
    with database_connection(application_name="datlas_sector_check") as connection:
        file_date = _file_date(connection)
        rows = connection.execute(
            "SELECT * FROM normalized.check_ba_sector_identities(%s)", (file_date,)
        ).fetchall()
    return dg.AssetCheckResult(
        passed=not rows,
        metadata={
            "file_date": file_date.isoformat(),
            "violation_count": len(rows),
            "violations_by_rule": dict(Counter(row[0] for row in rows)),
            "violations": [f"{r[0]}: {r[1]} {r[2]} published {r[3]} sum {r[4]}" for r in rows[:MAX_LISTED]],
        },
        description=(
            "Per Kreis and quarter: total = sections + unassigned; C = its three "
            "groups; N = N without temporary agency work + temporary agency work; "
            "B-F and G-U = their sections; total = A + B-F + G-U + unassigned. "
            "Exact where no part is suppressed; otherwise the published value is "
            "at least the visible sum."
        ),
    )


@dataclass
class SectorTotals:
    failures: list[str] = field(default_factory=list)
    exact: Counter = field(default_factory=Counter)
    bounded: Counter = field(default_factory=Counter)
    not_comparable: Counter = field(default_factory=Counter)
    documented: list[str] = field(default_factory=list)
    unassigned: dict = field(default_factory=dict)


def evaluate_sector_totals(
    rows: list[tuple],
    discrepancies: tuple[SectorSourceDiscrepancy, ...] = SECTOR_SOURCE_DISCREPANCIES,
    max_unassigned_share: float = MAX_UNASSIGNED_SHARE,
) -> SectorTotals:
    """Rules for the rows of normalized.check_ba_sector_totals:
    - published None: both sides have suppressed parts, not comparable;
    - Kreis sums of a Land and quarter with a documented discrepancy: accepted
      only at exactly the documented gap (kreise_to_land), listed otherwise;
    - Germany vs Länder: Germany may exceed the Länder by employees not
      assignable to a Land, at most max_unassigned_share of Germany for the
      total, and for a division at most the total gap of that date;
    - otherwise exact where no part is suppressed, published >= sum where one is.
    """
    documented_gaps = {(d.land_key, d.quarter): d for d in discrepancies}
    # Germany minus the Länder, per source and date: employees that cannot be
    # assigned to a Land (the cap for divisions).
    unassigned = {
        (comparison, quarter): published - summed
        for comparison, key, item, quarter, published, summed, suppressed in rows
        if comparison in ("laender_to_germany", "wz_laender_to_germany") and item == "total"
    }
    result = SectorTotals(unassigned=unassigned)
    for comparison, key, item, quarter, published, summed, suppressed in rows:
        label = f"{comparison} {key} {item} {quarter}: published {published}, sum {summed}"
        if published is None:
            result.not_comparable[comparison] += 1
            continue
        documented = documented_gaps.get((key, quarter))
        if comparison in ("kreise_to_land", "kreise_group_vs_wz") and documented:
            if comparison == "kreise_to_land" and published - summed != documented.kreise_below_land:
                result.failures.append(f"{label}; documented gap {documented.kreise_below_land}")
            else:
                result.documented.append(label)
            continue
        if comparison in ("laender_to_germany", "wz_laender_to_germany"):
            gap = published - summed
            cap = (
                published * max_unassigned_share if item == "total"
                else unassigned.get((comparison, quarter), 0)
            )
            if (suppressed and gap < 0) or (not suppressed and not 0 <= gap <= cap):
                result.failures.append(f"{label}; unassigned gap must be within [0, {cap:.0f}]")
            else:
                (result.bounded if suppressed or gap else result.exact)[comparison] += 1
            continue
        if suppressed:
            result.bounded[comparison] += 1
            if published < summed:
                result.failures.append(f"{label}; published below the visible sum")
        elif published != summed:
            result.failures.append(label)
        else:
            result.exact[comparison] += 1
    return result


@dg.asset_check(asset=NORMALIZED_SECTOR_VALUES_KEY, name="ba_sector_source_totals")
def ba_sector_source_totals() -> dg.AssetCheckResult:
    """Totals across Kreise, Länder, the two products and the Gemeindedaten."""
    with database_connection(application_name="datlas_sector_check") as connection:
        file_date = _file_date(connection)
        rows = connection.execute(
            "SELECT * FROM normalized.check_ba_sector_totals(%s)",
            (file_date,),
        ).fetchall()
    result = evaluate_sector_totals(rows)
    return dg.AssetCheckResult(
        passed=not result.failures,
        metadata={
            "file_date": file_date.isoformat(),
            "exact": dict(result.exact),
            "within_bounds": dict(result.bounded),
            "not_comparable_both_sides_suppressed": dict(result.not_comparable),
            "germany_minus_laender": {
                f"{c} {q}": int(v) for (c, q), v in sorted(result.unassigned.items())
            },
            "documented_source_discrepancies": result.documented,
            "kreis_vs_gemeindedaten": result.exact.get("kreis_vs_gemeindedaten", 0),
            "failures": result.failures[:MAX_LISTED],
        },
        description=(
            "Σ Kreise = Land (Regionalreport); Land totals and manufacturing "
            "groups of the Regionalreport = the WZ booklets of the same quarter; "
            "WZ divisions + 'keine Angabe' = WZ total; Germany = Σ Länder plus "
            "employees not assignable to a Land (at most 0.01 %, equal to the "
            "Gemeindedaten's unassigned row where both have the date); Kreis "
            "totals = Gemeindedaten employees at place of work. Exact where "
            "nothing is suppressed, bounded otherwise. Differences in the BA's "
            "own figures that were reviewed are listed in the contract and "
            "accepted only with exactly the documented size."
        ),
    )


@dg.asset_check(asset=NORMALIZED_SECTOR_VALUES_KEY, name="ba_sector_key_coverage")
def ba_sector_key_coverage() -> dg.AssetCheckResult:
    """Every Kreis, Land and Germany has values for the newest quarter."""
    with database_connection(application_name="datlas_sector_check") as connection:
        rows = connection.execute(
            """
            SELECT level, region_key, region_name, employees_total_status
            FROM analytical.current_sectors
            WHERE employees_total_status <> 'value'
            ORDER BY 1, 2
            """
        ).fetchall()
        counts = dict(
            connection.execute(
                "SELECT level, COUNT(*) FROM analytical.current_sectors GROUP BY 1"
            ).fetchall()
        )
        current = connection.execute(
            """
            SELECT level, MIN(reference_date), array_agg(DISTINCT geography_version)
            FROM analytical.current_sectors GROUP BY 1
            """
        ).fetchall()
        expected = {"sta": 1}
        versions = {}
        for level, day, level_versions in current:
            versions[level] = level_versions
            if level in ("krs", "lan"):
                expected[level] = connection.execute(
                    f"SELECT COUNT(*) FROM normalized.{'kreis' if level == 'krs' else 'land'} "
                    "WHERE geography_version = %s",
                    (geography_for(day).version,),
                ).fetchone()[0]
        territory_changed = [
            f"{key} {name}"
            for key, name in connection.execute(
                """
                SELECT region_key, region_name FROM analytical.current_sectors
                WHERE metal_electrical_steel_previous_year_status = 'territory_changed'
                ORDER BY 1
                """
            )
        ]
        names = connection.execute(
            """
            SELECT w.region_key, w.region_name, l.land_name
            FROM (SELECT DISTINCT region_key, region_name FROM raw.ba_wz_heft) AS w
            JOIN normalized.land AS l
              ON l.land_key = w.region_key
             AND l.geography_version = (
                 SELECT MIN(geography_version) FROM analytical.current_sectors WHERE level = 'lan')
            WHERE w.region_name <> l.land_name
            """
        ).fetchall()
    wrong_version = {
        level: v for level, v in versions.items()
        if level != "sta" and len(v) != 1
    }
    return dg.AssetCheckResult(
        passed=(
            not rows and not wrong_version
            and all(counts.get(level) == n for level, n in expected.items())
            and set(counts) == {"krs", "lan", "sta"}
        ),
        metadata={
            "regions_per_level": counts,
            "expected_per_level": expected,
            "geography_versions": {level: list(v) for level, v in versions.items()},
            "year_on_year_withheld_territory_changed": territory_changed,
            "without_total": [f"{r[0]} {r[1]} {r[2]}: {r[3]}" for r in rows[:MAX_LISTED]],
            "wz_region_names_differing_from_vg250": [f"{r[0]}: {r[1]} / {r[2]}" for r in names],
        },
        description=(
            "Every Kreis and Land of the geography verified for the newest "
            "quarter (401 Kreise from 2026), and Germany, has a total for that "
            "quarter, all on that one geography. Land names in the WZ booklets "
            "that differ from VG250 are listed for information, as are the "
            "Kreise whose territory changed since the previous-year quarter "
            "(no year-on-year comparison)."
        ),
    )


SECTOR_CHECKS = [
    ba_sector_source_contract,
    ba_sector_identities,
    ba_sector_source_totals,
    ba_sector_key_coverage,
]
