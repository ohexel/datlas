import dagster as dg

from src.dagster_pipeline.assets.raw import RAW_DESTATIS_GV_KEY
from src.database.connection import database_connection
from src.ingestion.contract import (
    CENSUS_GEOGRAPHY_VERSION,
    DESTATIS_GV_CONTRACT,
    GEOGRAPHY_VERSIONS,
)

MAX_LISTED = 50


@dg.asset_check(asset=RAW_DESTATIS_GV_KEY, name="geography_matches_destatis")
def geography_matches_destatis() -> dg.AssetCheckResult:
    """Every geography version gives the territory of the Destatis lists
    inside its verified range, and the end of that range is backed by one."""
    contract = DESTATIS_GV_CONTRACT
    failures: list[str] = []
    metadata: dict[str, object] = {}
    with database_connection(application_name="datlas_destatis_check") as connection:
        loaded = {
            row[0] for row in connection.execute("SELECT DISTINCT territorial_date FROM raw.destatis_gv")
        }
        for geography in GEOGRAPHY_VERSIONS:
            version = geography.version
            quarters = sorted(d for d in loaded if geography.covers(d))
            if version == CENSUS_GEOGRAPHY_VERSION:
                metadata[version] = "verified by check 1 (Zensus key coverage)"
                continue
            if geography.verified_to not in loaded:
                failures.append(
                    f"{version}: verified to {geography.verified_to}, but no Destatis "
                    "list of that date is loaded"
                )
            findings = connection.execute(
                "SELECT * FROM normalized.check_geography_destatis(%s, %s, %s, %s, %s)",
                (
                    version,
                    geography.verified_from,
                    geography.verified_to,
                    list(contract.keys_without_geometry),
                    contract.max_kreis_area_change_km2,
                ),
            ).fetchall()
            failures.extend(f"{version} {f[1]} {f[0]} {f[2]}: {f[3]}" for f in findings)
            metadata[version] = {
                "destatis_quarters": [d.isoformat() for d in quarters],
                "findings": len(findings),
            }
    return dg.AssetCheckResult(
        passed=not failures,
        metadata={**metadata, "failures": failures[:MAX_LISTED], "failure_count": len(failures)},
        description=(
            "Per geography version (ADR 022): for every Destatis quarter inside "
            "its verified range, the same Gemeinde and Kreis keys (apart from "
            "the Destatis rows without VG250 geometry), and no Kreis whose "
            "cadastral area changes by more than "
            f"{contract.max_kreis_area_change_km2} km² within the range. The "
            "last verified date must be one of the loaded quarters. The Zensus "
            "geography is verified by check 1."
        ),
    )


DESTATIS_CHECKS = [geography_matches_destatis]
