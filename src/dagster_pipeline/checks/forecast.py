"""Germany checks 4-6. Thresholds are documented in docs/pipeline.md."""

from datetime import timedelta

import dagster as dg

from src.database.connection import database_connection
from src.dagster_pipeline.assets.forecast import (
    ANALYTICAL_CURRENT_FORECAST_KEY,
    NORMALIZED_ICON_BRIDGE_KEY,
)
from src.ingestion.contract import FORECAST_GEOGRAPHY_VERSION, geography_version
from src.database.forecast import SOURCE_GRID_ID


# Check 4 (handover): Σ intersection / Gemeinde area >= 0.999.
MIN_BRIDGE_COVERAGE = 0.999
# Check 6: physical plausibility bounds, °C.
TEMPERATURE_BOUNDS_C = (-50.0, 50.0)
APPARENT_TEMPERATURE_BOUNDS_C = (-70.0, 60.0)
MAX_LISTED = 50


@dg.asset_check(asset=NORMALIZED_ICON_BRIDGE_KEY, name="bridge_coverage")
def bridge_coverage() -> dg.AssetCheckResult:
    """Check 4: every Gemeinde is covered by ICON cells."""
    with database_connection(application_name="datlas_check4") as connection:
        exceptions = connection.execute(
            "SELECT * FROM normalized.check_bridge_coverage(%s, %s, %s)",
            (FORECAST_GEOGRAPHY_VERSION, SOURCE_GRID_ID, MIN_BRIDGE_COVERAGE),
        ).fetchall()
        low, high, gemeinden = connection.execute(
            """
            SELECT MIN(s), MAX(s), COUNT(*) FROM (
                SELECT SUM(fraction_of_gemeinde) AS s
                FROM normalized.icon_cell_gemeinde_bridge
                WHERE geography_version = %s AND source_grid_id = %s
                GROUP BY ars
            ) AS coverage
            """,
            (FORECAST_GEOGRAPHY_VERSION, SOURCE_GRID_ID),
        ).fetchone()
    return dg.AssetCheckResult(
        passed=not exceptions and int(gemeinden) > 0,
        metadata={
            "geography_version": FORECAST_GEOGRAPHY_VERSION,
            "min_coverage": MIN_BRIDGE_COVERAGE,
            "gemeinden_in_bridge": int(gemeinden),
            "observed_min_coverage": float(low or 0),
            "observed_max_coverage": float(high or 0),
            "exceptions": [f"{r[0]} {r[1]}: {r[2]:.6f}" for r in exceptions[:MAX_LISTED]],
            "exception_count": len(exceptions),
        },
        description="Σ cell intersection area / Gemeinde area is within [0.999, 1].",
    )


@dg.asset_check(asset=ANALYTICAL_CURRENT_FORECAST_KEY, name="forecast_completeness")
def forecast_completeness() -> dg.AssetCheckResult:
    """Check 5: the served run is the newest loaded run.

    The served run is complete by definition (current_run), so the check
    looks for what that rule hides: a newer run that never completed, for
    example after a failed download or a refused partition. Warning only, as
    a newer run may still be loading."""
    with database_connection(application_name="datlas_check5") as connection:
        runs = connection.execute(
            """
            SELECT run_time_utc, lead_time_count, gemeinde_lead_row_count,
                   expected_row_count, is_complete, geography_version
            FROM normalized.forecast_run_completeness
            ORDER BY run_time_utc DESC
            """
        ).fetchall()
        current = connection.execute(
            "SELECT run_time_utc FROM analytical.current_run"
        ).fetchone()
    served = None if current is None else current[0]
    passed = served is not None and runs[0][0] == served
    return dg.AssetCheckResult(
        passed=passed,
        severity=dg.AssetCheckSeverity.WARN,
        metadata={
            "current_run_time_utc": None if served is None else served.isoformat(),
            "runs": [
                f"{r[0].isoformat()} ({r[5]}): {r[1]}/25 leads, {r[2]}/{r[3]} rows, "
                f"{'complete' if r[4] else 'incomplete'}"
                for r in runs
            ],
        },
        description=(
            "The served run (all Gemeinden × 25 lead times) is the newest "
            "loaded run; a newer incomplete run is listed and fails the check."
        ),
    )


@dg.asset_check(asset=ANALYTICAL_CURRENT_FORECAST_KEY, name="forecast_plausibility")
def forecast_plausibility() -> dg.AssetCheckResult:
    """Check 6: physical bounds and no NULLs, for Gemeinden and cells."""
    t_low, t_high = TEMPERATURE_BOUNDS_C
    a_low, a_high = APPARENT_TEMPERATURE_BOUNDS_C
    with database_connection(application_name="datlas_check6") as connection:
        row = connection.execute(
            """
            WITH cur AS (SELECT * FROM analytical.current_run),
            g AS (
                SELECT f.* FROM normalized.gemeinde_forecast AS f, cur
                WHERE f.run_time_utc = cur.run_time_utc
                  AND f.geography_version = cur.geography_version
            ),
            c AS (
                SELECT w.* FROM normalized.icon_cell_value AS w
                JOIN normalized.forecast_run AS r USING (run_time_utc)
                JOIN cur ON cur.run_time_utc = r.run_time_utc
                        AND cur.geography_version = r.geography_version
            )
            SELECT
                (SELECT COUNT(*) FROM g),
                (SELECT COUNT(*) FROM g WHERE temperature_c IS NULL
                    OR apparent_temperature_shade_c IS NULL),
                (SELECT COUNT(*) FROM g WHERE temperature_c NOT BETWEEN %s AND %s
                    OR apparent_temperature_shade_c NOT BETWEEN %s AND %s),
                (SELECT COUNT(*) FROM c),
                (SELECT COUNT(*) FROM c WHERE temperature_c IS NULL
                    OR apparent_temperature_shade_c IS NULL),
                (SELECT COUNT(*) FROM c WHERE temperature_c NOT BETWEEN %s AND %s
                    OR apparent_temperature_shade_c NOT BETWEEN %s AND %s),
                (SELECT MIN(temperature_c) FROM g), (SELECT MAX(temperature_c) FROM g),
                (SELECT MIN(apparent_temperature_shade_c) FROM g),
                (SELECT MAX(apparent_temperature_shade_c) FROM g)
            """,
            (t_low, t_high, a_low, a_high, t_low, t_high, a_low, a_high),
        ).fetchone()
    g_rows, g_null, g_out, c_rows, c_null, c_out, t_min, t_max, a_min, a_max = row
    passed = g_rows > 0 and c_rows > 0 and not (g_null or g_out or c_null or c_out)
    return dg.AssetCheckResult(
        passed=passed,
        metadata={
            "temperature_bounds_c": list(TEMPERATURE_BOUNDS_C),
            "apparent_temperature_bounds_c": list(APPARENT_TEMPERATURE_BOUNDS_C),
            "gemeinde_rows": int(g_rows),
            "gemeinde_null_rows": int(g_null),
            "gemeinde_out_of_bounds_rows": int(g_out),
            "cell_rows": int(c_rows),
            "cell_null_rows": int(c_null),
            "cell_out_of_bounds_rows": int(c_out),
            "observed_temperature_c": [t_min, t_max],
            "observed_apparent_temperature_c": [a_min, a_max],
        },
        description="Current run: no NULLs, values within physical bounds.",
    )


@dg.asset_check(asset=ANALYTICAL_CURRENT_FORECAST_KEY, name="forecast_geography_verified")
def forecast_geography_verified() -> dg.AssetCheckResult:
    """The served run is on the forecast geography, and its valid times lie
    inside that version's verified range (ADR 022). Warning only: after the
    last verified Destatis list, a newer territorial change may exist that
    no source has shown yet; extend the range once the next list matches."""
    with database_connection(application_name="datlas_forecast_geography") as connection:
        current = connection.execute(
            "SELECT geography_version, run_time_utc FROM analytical.current_run"
        ).fetchone()
    geography = geography_version(FORECAST_GEOGRAPHY_VERSION)
    if current is None:
        return dg.AssetCheckResult(
            passed=False, severity=dg.AssetCheckSeverity.WARN,
            metadata={"current_run": None},
            description="No complete run is served.",
        )
    version, run_time = current
    last_valid = (run_time + timedelta(hours=24)).date()
    return dg.AssetCheckResult(
        passed=version == FORECAST_GEOGRAPHY_VERSION and geography.covers(last_valid),
        severity=dg.AssetCheckSeverity.WARN,
        metadata={
            "current_run_time_utc": run_time.isoformat(),
            "current_run_geography_version": version,
            "forecast_geography_version": FORECAST_GEOGRAPHY_VERSION,
            "verified_from": geography.verified_from.isoformat(),
            "verified_to": geography.verified_to.isoformat(),
            "last_valid_date": last_valid.isoformat(),
        },
        description=(
            "The served run is on the forecast geography and its last valid "
            "date is inside the range verified against the Destatis Gemeinde "
            "lists. Warning only: a date past the range means no newer list "
            "has been checked yet, not that the boundaries are wrong."
        ),
    )


FORECAST_CHECKS = [
    bridge_coverage,
    forecast_completeness,
    forecast_plausibility,
    forecast_geography_verified,
]
