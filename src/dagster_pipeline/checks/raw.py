import dagster as dg

from src.database.connection import database_connection
from src.dagster_pipeline.assets.raw import (
    RAW_VG250_KEY,
    RAW_ZENSUS2022_POPULATION_KEY,
)
from src.ingestion.contract import GEOGRAPHY_VERSIONS, ZENSUS_CONTRACT


@dg.asset_check(asset=RAW_VG250_KEY, name="vg250_source_contract")
def vg250_source_contract() -> dg.AssetCheckResult:
    """Per vintage and level: delivered and GF = 4 feature counts, unique ARS,
    validity."""
    contracts = {g.vg250.archive_sha256: g for g in GEOGRAPHY_VERSIONS}
    with database_connection(application_name="datlas_vg250_check") as connection:
        rows = connection.execute(
            """
            SELECT
                source_sha256,
                level,
                COUNT(*),
                COUNT(*) FILTER (WHERE gf = 4),
                COUNT(DISTINCT ars) FILTER (WHERE gf = 4),
                COUNT(*) FILTER (
                    WHERE geometry_source IS NULL
                       OR NOT ST_IsValid(geometry_source)
                )
            FROM raw.vg250
            WHERE source_sha256 = ANY(%s)
            GROUP BY source_sha256, level
            """,
            (list(contracts),),
        ).fetchall()

    observed: dict[str, dict[str, tuple]] = {}
    for sha256, level, *values in rows:
        observed.setdefault(contracts[sha256].version, {})[level] = tuple(values)
    failures: list[str] = []
    for geography in GEOGRAPHY_VERSIONS:
        version = geography.version
        for level, (total, land) in geography.vg250.feature_counts.items():
            got = observed.get(version, {}).get(level)
            if got is None:
                failures.append(f"{version} {level}: no rows")
                continue
            got_total, got_land, got_unique, got_invalid = got
            if got_total != total:
                failures.append(f"{version} {level}: {got_total} features, expected {total}")
            if got_land != land or got_unique != land:
                failures.append(
                    f"{version} {level}: {got_land} GF=4 features / {got_unique} "
                    f"distinct ARS, expected {land} each"
                )
            if got_invalid:
                failures.append(f"{version} {level}: {got_invalid} missing/invalid geometries")

    return dg.AssetCheckResult(
        passed=not failures,
        metadata={
            "observed": {
                version: {
                    level: {
                        "features": int(values[0]),
                        "gf4_features": int(values[1]),
                        "gf4_distinct_ars": int(values[2]),
                        "invalid_geometries": int(values[3]),
                    }
                    for level, values in levels.items()
                }
                for version, levels in observed.items()
            },
            "failures": failures,
        },
        description=(
            "For every geography version, the raw rows of its VG250 vintage "
            "reproduce the contracted feature counts per level; GF = 4 holds "
            "exactly one record per ARS (BKG VG250 documentation, attribute GF)."
        ),
    )


@dg.asset_check(
    asset=RAW_ZENSUS2022_POPULATION_KEY,
    name="zensus2022_population_source_contract",
)
def zensus2022_population_source_contract() -> dg.AssetCheckResult:
    """Per extract: region count, all five age classes, Germany total rows."""
    expected_hashes = {
        extract.csv_sha256: extract for extract in ZENSUS_CONTRACT.extracts
    }
    with database_connection(application_name="datlas_zensus_check") as connection:
        rows = connection.execute(
            """
            SELECT
                source_sha256,
                COUNT(DISTINCT variable_1_attribute_code) FILTER (
                    WHERE variable_1_code <> 'GEODL1'
                ),
                COUNT(DISTINCT variable_1_attribute_code) FILTER (
                    WHERE variable_2_attribute_code IS NULL
                      AND value_unit = 'Anzahl'
                      AND value ~ '^[0-9]+$'
                      AND variable_1_code <> 'GEODL1'
                ),
                COUNT(DISTINCT variable_2_attribute_code) FILTER (
                    WHERE variable_2_attribute_code IS NOT NULL
                ),
                COUNT(*) FILTER (WHERE variable_1_code = 'GEODL1'),
                MIN(time_value),
                MAX(time_value)
            FROM raw.zensus2022_population
            WHERE source_sha256 = ANY(%s)
            GROUP BY source_sha256
            """,
            (list(expected_hashes),),
        ).fetchall()

    observed = {row[0]: row[1:] for row in rows}
    failures: list[str] = []
    metadata: dict[str, dict] = {}
    for sha256, extract in expected_hashes.items():
        got = observed.get(sha256)
        name = extract.regional_variable
        if got is None:
            failures.append(f"{name}: not loaded")
            continue
        regions, regions_total, classes, germany_rows, first, last = got
        metadata[name] = {
            "regions": int(regions),
            "regions_with_numeric_total": int(regions_total),
            "age_classes": int(classes),
            "germany_rows": int(germany_rows),
        }
        if regions != extract.region_count or regions_total != extract.region_count:
            failures.append(
                f"{name}: {regions} regions / {regions_total} with a numeric total, "
                f"expected {extract.region_count}"
            )
        if classes != len(ZENSUS_CONTRACT.age_class_codes):
            failures.append(f"{name}: {classes} age classes, expected 5")
        if germany_rows == 0:
            failures.append(f"{name}: no Germany (GEODL1) rows")
        reference = ZENSUS_CONTRACT.reference_date.isoformat()
        if first != reference or last != reference:
            failures.append(f"{name}: reference date {first}..{last}, expected {reference}")

    return dg.AssetCheckResult(
        passed=not failures,
        metadata={"observed": metadata, "failures": failures},
        description=(
            "Each Zensus extract covers the contracted number of regions, "
            "every region has a numeric total population, all five age "
            "classes exist, the "
            "Germany total is present and the reference date is 2022-05-15."
        ),
    )


RAW_CHECKS = [
    vg250_source_contract,
    zensus2022_population_source_contract,
]
