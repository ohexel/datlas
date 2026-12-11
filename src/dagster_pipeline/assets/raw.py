import dagster as dg

from src.dagster_pipeline.groups import STATIC_GROUP
import requests

from src.ingestion.static_sources import (
    acquire_vg250,
    acquire_zensus,
    extract_vg250_geopackage,
)
from src.ingestion.contract import GEOGRAPHY_VERSIONS, ZENSUS_CONTRACT
from src.ingestion.static_raw_load import load_vg250_raw, load_zensus_raw



RAW_VG250_KEY = dg.AssetKey(["raw", "vg250"])
RAW_ZENSUS2022_POPULATION_KEY = dg.AssetKey(["raw", "zensus2022_population"])
# Defined in assets/destatis.py; the key lives here so normalized assets can
# depend on it without a circular import.
RAW_DESTATIS_GV_KEY = dg.AssetKey(["raw", "destatis_gv"])


@dg.asset(
    key=RAW_VG250_KEY,
    group_name=STATIC_GROUP,
    description=(
        "BKG VG250 Staat, Land, Kreis and Gemeinde features as delivered, "
        "after checksum verification: one vintage per geography version "
        "(ADR 022)."
    ),
)
def raw_vg250(context: dg.AssetExecutionContext) -> None:
    metadata: dict[str, object] = {}
    load_seconds = 0.0
    with requests.Session() as session:
        for geography in GEOGRAPHY_VERSIONS:
            contract = geography.vg250
            archive = acquire_vg250(session, contract)
            extract_vg250_geopackage(archive.path, contract)
            results = load_vg250_raw(contract)
            metadata[geography.version] = {
                "source_url": contract.source_url,
                "source_sha256": archive.sha256,
                "downloaded": archive.downloaded,
                **{
                    f"rows_{result.target_table.split(':')[1].rstrip(']')}": (
                        result.row_count
                    )
                    for result in results
                },
            }
            load_seconds += sum(result.duration_seconds for result in results)
    metadata["load_duration_seconds"] = round(load_seconds, 2)
    context.add_output_metadata(metadata)


@dg.asset(
    key=RAW_ZENSUS2022_POPULATION_KEY,
    group_name=STATIC_GROUP,
    description=(
        "Zensus 2022 table 1000A-1003 (age, 5 classes; Gebietsstand "
        "15.05.2022) for Länder, Kreise and Gemeinden, as delivered by "
        "the Zensus API after checksum verification."
    ),
)
def raw_zensus2022_population(context: dg.AssetExecutionContext) -> None:
    with requests.Session() as session:
        acquired = acquire_zensus(session)
    results = load_zensus_raw()

    context.add_output_metadata(
        {
            "table_code": ZENSUS_CONTRACT.table_code,
            "reference_date": ZENSUS_CONTRACT.reference_date.isoformat(),
            "downloaded_files": sum(item.downloaded for item in acquired),
            **{
                f"rows_{extract.regional_variable}": result.row_count
                for extract, result in zip(ZENSUS_CONTRACT.extracts, results)
            },
        }
    )


RAW_ASSETS = [
    raw_vg250,
    raw_zensus2022_population,
]
