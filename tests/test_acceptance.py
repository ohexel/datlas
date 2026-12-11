"""Acceptance: run after `python -m src.run_static` and at least one
complete `python -m src.run_forecast`. Reads the installed database
only; writes nothing.

    uv run --env-file .env python -m pytest -m acceptance tests/test_acceptance.py
"""

from datetime import date

import pytest

from src.database.connection import database_connection
from src.ingestion.contract import (
    FORECAST_GEOGRAPHY_VERSION,
    geography_for,
    geography_version,
)


pytestmark = pytest.mark.acceptance

LEAD_TIMES = 25
# Roll-up identities: floating-point summation order only.
ROLLUP_TOLERANCE_C = 1e-9


def _one(sql: str, params: tuple | dict = ()) -> tuple:
    with database_connection(application_name="datlas_acceptance") as connection:
        return connection.execute(sql, params).fetchone()


def _all(sql: str, params: tuple | dict = ()) -> list[tuple]:
    with database_connection(application_name="datlas_acceptance") as connection:
        return connection.execute(sql, params).fetchall()


def _regions_on(day, table: str) -> int:
    """Number of Kreise or Länder of the geography verified for a date (ADR 022)."""
    from src.ingestion.contract import geography_for

    return geography_for(day).vg250.feature_counts[{"kreis": "krs", "land": "lan"}[table]][1]


def _counts(version: str) -> tuple[int, int, int]:
    """Länder, Kreise and Gemeinden of a geography version."""
    counts = geography_version(version).vg250.feature_counts
    return counts["lan"][1], counts["krs"][1], counts["gem"][1]


def _names_every_region(export: dict, levels: tuple[str, ...]) -> None:
    """Each theme file names its own regions (ADR 022, WP9): the page reads
    names and parents from the file of the shown theme."""
    for level in levels:
        for key, record in export[level].items():
            assert record["name"], (level, key)
            if level == "krs":
                assert record["land_key"] in export["lan"], key
            if level == "gem":
                assert record["kreis_key"] in export["krs"], key


def test_all_checks_pass_on_installed_data() -> None:
    from src.dagster_pipeline.checks.database_spatial import SPATIAL_CHECKS
    from src.dagster_pipeline.checks.destatis import DESTATIS_CHECKS
    from src.dagster_pipeline.checks.employment import EMPLOYMENT_CHECKS
    from src.dagster_pipeline.checks.forecast import FORECAST_CHECKS
    from src.dagster_pipeline.checks.normalized import NORMALIZED_CHECKS
    from src.dagster_pipeline.checks.raw import RAW_CHECKS
    from src.dagster_pipeline.checks.sectors import SECTOR_CHECKS
    from src.dagster_pipeline.definitions import defs

    checks = (
        *SPATIAL_CHECKS,
        *RAW_CHECKS,
        *NORMALIZED_CHECKS,
        *DESTATIS_CHECKS,
        *FORECAST_CHECKS,
        *EMPLOYMENT_CHECKS,
        *SECTOR_CHECKS,
    )
    registered = {key.name for key in defs.resolve_asset_graph().asset_check_keys}
    assert {check.check_key.name for check in checks} == registered

    for check in checks:
        result = check.node_def.compute_fn.decorated_fn()
        if check.check_key.name == "forecast_geography_verified":
            # A warning by design once a run lies past the last verified
            # Destatis list (ADR 022); the served version must still match.
            metadata = {k: getattr(v, "value", v) for k, v in result.metadata.items()}
            assert metadata["current_run_geography_version"] == metadata["forecast_geography_version"]
            continue
        assert result.passed, (check.check_key.name, result.metadata)


def _current_run_counts() -> tuple[int, int, int]:
    """Länder, Kreise and Gemeinden of the served run's geography."""
    from src.ingestion.contract import geography_version

    (version,) = _one("SELECT geography_version FROM analytical.current_run")
    counts = geography_version(version).vg250.feature_counts
    return counts["lan"][1], counts["krs"][1], counts["gem"][1]


def test_current_views_are_complete_at_all_four_levels() -> None:
    LAENDER, KREISE, GEMEINDEN = _current_run_counts()
    row = _one(
        """
        SELECT
            (SELECT COUNT(*) FROM analytical.current_gemeinde_forecast_25h),
            (SELECT COUNT(DISTINCT ars) FROM analytical.current_gemeinde_forecast_25h),
            (SELECT COUNT(*) FROM analytical.current_kreis_forecast_25h),
            (SELECT COUNT(*) FROM analytical.current_land_forecast_25h),
            (SELECT COUNT(*) FROM analytical.current_bund_forecast_25h),
            (SELECT COUNT(*) FROM analytical.current_gemeinde_summary),
            (SELECT COUNT(DISTINCT run_time_utc) FROM analytical.current_kreis_forecast_25h),
            (SELECT COUNT(DISTINCT lead_hour) FROM analytical.current_bund_forecast_25h)
        """
    )
    assert row == (
        GEMEINDEN * LEAD_TIMES,
        GEMEINDEN,
        KREISE * LEAD_TIMES,
        LAENDER * LEAD_TIMES,
        LEAD_TIMES,
        GEMEINDEN,
        1,
        LEAD_TIMES,
    )


def test_rollups_are_consistent_across_levels() -> None:
    # Area: Σ over Länder of (Land mean × Land area) / Σ area = Bund mean.
    # Population: same identity with Land population weights.
    row = _one(
        """
        WITH land AS (
            SELECT lead_hour,
                   SUM(temperature_area_weighted_c * area_m2) / SUM(area_m2) AS t_area,
                   SUM(temperature_population_weighted_c * population_total)
                       / SUM(population_total) AS t_pop
            FROM analytical.current_land_forecast_25h
            GROUP BY lead_hour
        )
        SELECT MAX(ABS(land.t_area - b.temperature_area_weighted_c)),
               MAX(ABS(land.t_pop - b.temperature_population_weighted_c)),
               (SELECT SUM(population_total) FROM analytical.current_land_forecast_25h
                WHERE lead_hour = 0)
        FROM land
        JOIN analytical.current_bund_forecast_25h AS b USING (lead_hour)
        """
    )
    area_difference, population_difference, population = row
    assert area_difference < ROLLUP_TOLERANCE_C
    assert population_difference < ROLLUP_TOLERANCE_C
    # Population weights: the Destatis update on the forecast geography
    # (ADR 022, D1 b; check population_update_totals), on 31.12.2025.
    assert population == 83_467_117


def test_map_values_export_is_complete_for_the_current_run() -> None:
    from src.export_germany_dashboard import collect_values

    with database_connection(application_name="datlas_acceptance") as connection:
        values = collect_values(connection)  # raises on any gap
        current = connection.execute(
            "SELECT run_time_utc FROM analytical.current_run"
        ).fetchone()[0]
    assert values["run_time_utc"] == current.strftime("%Y-%m-%dT%H:%MZ")
    assert values["schema"] == 3
    assert values["geography_version"] == FORECAST_GEOGRAPHY_VERSION
    assert values["tiles"] == f"{FORECAST_GEOGRAPHY_VERSION}.pmtiles"
    assert len(values["valid_times_berlin"]) == LEAD_TIMES
    assert (len(values["lan"]), len(values["krs"]), len(values["gem"])) == _counts(
        FORECAST_GEOGRAPHY_VERSION
    )
    _names_every_region(values, ("lan", "krs", "gem"))
    assert values["krs"]["06415"]["name"] == "Hanau"
    # Destatis update on 31.12.2025 (ADR 022, D1 b).
    assert values["population_reference_date"] == "2025-12-31"
    assert values["bund"]["population_total"] == 83_467_117
    # Minima for the Höchst-/Tiefstwerte switch: present everywhere, never
    # above the maximum of the same measure.
    for level in ("gem", "krs", "lan"):
        for record in values[level].values():
            minima = [k for k in record if k.startswith("min_") and k.endswith("_c")]
            assert len(minima) == (2 if level == "gem" else 4)
            for k in minima:
                assert ("max_" + k[4:]) in record and (k.removesuffix("_c") + "_lead_hour") in record
                if record[k] is not None:
                    assert record[k] <= record["max_" + k[4:]]
    bund = values["bund"]
    for weighting in ("area", "population"):
        key = f"apparent_temperature_shade_{weighting}_weighted_c"
        assert bund[f"min_{key}"] <= bund[f"max_{key}"]


# ---------------------------------------------------------------------------
# Second theme: employment (BA Gemeindedaten), after python -m src.run_employment
# ---------------------------------------------------------------------------
def test_employment_view_covers_every_region_with_an_explicit_status() -> None:
    from src.ingestion.contract import BA_GEMEINDEDATEN_CONTRACT

    rows = dict(
        ((level, status), count)
        for level, status, count in _all(
            """
            SELECT level, jobs_ratio_status, COUNT(*)
            FROM analytical.current_employment GROUP BY 1, 2
            """
        )
    )
    reference_date = _one(
        "SELECT DISTINCT reference_date FROM analytical.current_employment"
    )[0]
    from src.ingestion.contract import geography_for

    known = BA_GEMEINDEDATEN_CONTRACT.vintage(reference_date)
    geography = geography_for(reference_date)
    versions = {row[0] for row in _all("SELECT DISTINCT geography_version FROM analytical.current_employment")}
    assert versions == {geography.version}
    counts = geography.vg250.feature_counts
    assert sum(c for (level, _), c in rows.items() if level == "gem") == counts["gem"][1]
    assert rows[("krs", "value")] == counts["krs"][1]
    assert rows[("lan", "value")] == counts["lan"][1]
    assert rows[("sta", "value")] == 1
    if known is not None:
        # Not reported: unincorporated areas (no employees) and the
        # contract's exceptions for this vintage, nothing else.
        reasons = dict(_all(
            """
            SELECT not_reported_reason, COUNT(*) FROM analytical.current_employment
            WHERE level = 'gem' AND jobs_ratio_status = 'not_reported' GROUP BY 1
            """
        ))
        assert set(reasons) <= {"no_source_record_unincorporated", "no_source_record"}
        assert reasons.get("no_source_record", 0) == len(known.geography_without_source)
        assert rows[("gem", "not_reported")] == sum(reasons.values())
    # The ratio is exactly the quotient of the two published values.
    mismatches = _one(
        """
        SELECT COUNT(*) FROM analytical.current_employment
        WHERE jobs_ratio_status = 'value'
          AND jobs_ratio IS DISTINCT FROM employees_workplace / employees_residence
        """
    )[0]
    assert mismatches == 0


def test_employment_export_is_complete() -> None:
    from src.export_germany_dashboard import collect_employment

    with database_connection(application_name="datlas_acceptance") as connection:
        employment = collect_employment(connection)
    assert employment is not None
    # On the geography of its reference date, not the forecast's.
    version = geography_for(date.fromisoformat(employment["reference_date"])).version
    assert employment["schema"] == 2
    assert (employment["geography_version"], employment["tiles"]) == (version, f"{version}.pmtiles")
    assert (len(employment["lan"]), len(employment["krs"]), len(employment["gem"])) == _counts(version)
    _names_every_region(employment, ("lan", "krs", "gem"))
    bund = employment["bund"]
    assert bund["jobs_ratio_status"] == "value"
    assert bund["employees_workplace"] >= sum(
        r["employees_workplace"] for r in employment["lan"].values()
    )


# ---------------------------------------------------------------------------
# Third theme: sectors, after python -m src.run_sectors
# ---------------------------------------------------------------------------
def test_sector_view_covers_every_kreis_and_land_with_an_explicit_status() -> None:
    (kreis_date,) = _one("SELECT MAX(reference_date) FROM analytical.current_sectors WHERE level = 'krs'")
    (land_date,) = _one("SELECT MAX(reference_date) FROM analytical.current_sectors WHERE level = 'lan'")
    rows = dict(
        ((level, status), count)
        for level, status, count in _all(
            """
            SELECT level, employees_total_status, COUNT(*)
            FROM analytical.current_sectors GROUP BY 1, 2
            """
        )
    )
    assert rows == {
        ("krs", "value"): _regions_on(kreis_date, "kreis"),
        ("lan", "value"): _regions_on(land_date, "land"),
        ("sta", "value"): 1,
    }
    # Land groups are own calculations with a stated basis; Kreis groups are
    # published as they are.
    bases = {
        (level, basis)
        for level, basis in _all(
            "SELECT DISTINCT level, metal_electrical_steel_basis FROM analytical.current_sectors"
        )
    }
    assert {basis for level, basis in bases if level == "krs"} == {"published"}
    assert {basis for level, basis in bases if level != "krs"} <= {"sum_of_divisions", "sum_of_kreise"}
    # The four divisions exist only for Länder and Germany.
    statuses = {
        row[0]
        for row in _all(
            "SELECT DISTINCT motor_vehicles_status FROM analytical.current_sectors WHERE level = 'krs'"
        )
    }
    assert statuses == {"not_published_at_level"}
    # A share exists exactly where both values are published.
    mismatches = _one(
        """
        SELECT COUNT(*) FROM analytical.current_sectors
        WHERE (metal_electrical_steel_share_status = 'value')
              <> (metal_electrical_steel_status = 'value' AND employees_total_status = 'value')
           OR metal_electrical_steel_share IS DISTINCT FROM
              CASE WHEN metal_electrical_steel_share_status = 'value'
                   THEN metal_electrical_steel / employees_total END
        """
    )[0]
    assert mismatches == 0


def test_regionalreport_counts_employees_at_place_of_work() -> None:
    # Where both BA products have the same date (30 June), the Kreis totals of
    # the Regionalreport equal the Gemeindedaten's employees at place of work.
    # Each source keeps one geography version per date (ADR 022).
    day, compared, different = _one(
        """
        SELECT MIN(r.reference_date), COUNT(*), COUNT(*) FILTER (WHERE r.value <> g.value)
        FROM normalized.indicator_value AS r
        JOIN normalized.indicator_value AS g
          ON g.level = 'krs' AND g.region_key = r.region_key
         AND g.reference_date = r.reference_date
         AND g.indicator_code = 'employees_workplace' AND g.value_status = 'value'
        WHERE r.level = 'krs' AND r.indicator_code = 'sector_total' AND r.value_status = 'value'
        """
    )
    assert compared == _regions_on(day, "kreis")
    assert different == 0


def test_year_on_year_change_is_withheld_only_where_a_kreis_changed_territory() -> None:
    # ADR 022: 31.03.2026 lies on vg250-2026-01-01, 31.03.2025 on
    # vg250-2025-12-31. Between them only Hanau left Main-Kinzig.
    withheld = _all(
        """
        SELECT region_key, metal_electrical_steel_previous_year
        FROM analytical.current_sectors
        WHERE metal_electrical_steel_previous_year_status = 'territory_changed'
        ORDER BY 1
        """
    )
    (kreis_date,) = _one("SELECT MAX(reference_date) FROM analytical.current_sectors WHERE level = 'krs'")
    if kreis_date.year == 2026:
        assert withheld == [("06415", None), ("06435", None)]
    assert all(previous is None for _, previous in withheld)


def test_sector_export_is_complete() -> None:
    from src.export_germany_dashboard import collect_sectors

    with database_connection(application_name="datlas_acceptance") as connection:
        sectors = collect_sectors(connection)
    assert sectors is not None
    version = geography_for(date.fromisoformat(sectors["kreis_reference_date"])).version
    assert sectors["schema"] == 2
    assert (sectors["geography_version"], sectors["tiles"]) == (version, f"{version}.pmtiles")
    assert (len(sectors["lan"]), len(sectors["krs"])) == _counts(version)[:2]
    _names_every_region(sectors, ("lan", "krs"))
    bund = sectors["bund"]
    for measure in ("motor_vehicles", "machinery", "chemicals", "steel", "metal_electrical_steel"):
        assert bund[measure] is not None and bund[measure] < bund["employees_total"]
    assert all("motor_vehicles" not in record for record in sectors["krs"].values())
