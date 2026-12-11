from dataclasses import asdict

import dagster as dg

from src.dagster_pipeline.groups import STATIC_GROUP

from src.dagster_pipeline.assets.raw import (
    RAW_DESTATIS_GV_KEY,
    RAW_VG250_KEY,
    RAW_ZENSUS2022_POPULATION_KEY,
)
from src.ingestion.contract import CENSUS_GEOGRAPHY_VERSION, GEOGRAPHY_VERSIONS
from src.database.normalize import (
    refresh_hierarchy,
    refresh_population,
    refresh_population_update,
)


NORMALIZED_HIERARCHY_KEY = dg.AssetKey(["normalized", "hierarchy"])
NORMALIZED_POPULATION_KEY = dg.AssetKey(["normalized", "population"])


@dg.asset(
    key=NORMALIZED_HIERARCHY_KEY,
    deps=[RAW_VG250_KEY],
    group_name=STATIC_GROUP,
    description=(
        "normalized.land, kreis and gemeinde: VG250 land parts "
        "(GF = 4) with parent keys, EPSG:3035 geometry and area, one "
        "hierarchy per geography version (ADR 022)."
    ),
)
def normalized_hierarchy(context: dg.AssetExecutionContext) -> None:
    context.add_output_metadata(
        {
            geography.version: asdict(refresh_hierarchy(geography.version))
            for geography in GEOGRAPHY_VERSIONS
        }
    )


@dg.asset(
    key=NORMALIZED_POPULATION_KEY,
    deps=[NORMALIZED_HIERARCHY_KEY, RAW_ZENSUS2022_POPULATION_KEY, RAW_DESTATIS_GV_KEY],
    group_name=STATIC_GROUP,
    description=(
        "normalized.gemeinde_population: Zensus 2022 total population per "
        "Gemeinde on the Zensus geography, and the Destatis population update "
        "(31.12.2025) on the forecast geography (ADR 022); NULL with an "
        "explicit status, never 0, when there is no record. Also "
        "zensus_published_population (published Bund/Land/Kreis/Gemeinde "
        "totals for source checks)."
    ),
)
def normalized_population(context: dg.AssetExecutionContext) -> None:
    census = refresh_population(CENSUS_GEOGRAPHY_VERSION)
    update = refresh_population_update()
    context.add_output_metadata(
        {
            CENSUS_GEOGRAPHY_VERSION: asdict(census),
            update.geography_version: asdict(update),
        }
    )


NORMALIZED_ASSETS = [
    normalized_hierarchy,
    normalized_population,
]
