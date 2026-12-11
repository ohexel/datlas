"""Destatis Gemeindeverzeichnis, quarterly: the official list of units per
quarter-end that verifies each geography version (ADR 022)."""

import dagster as dg
import requests

from src.dagster_pipeline.assets.normalized import NORMALIZED_HIERARCHY_KEY
from src.dagster_pipeline.assets.raw import RAW_DESTATIS_GV_KEY
from src.dagster_pipeline.groups import STATIC_GROUP
from src.database.connection import database_connection
from src.ingestion.contract import DESTATIS_GV_CONTRACT
from src.ingestion.destatis_gv import acquire_destatis_gv, load_destatis_gv_raw


@dg.asset(
    key=RAW_DESTATIS_GV_KEY,
    deps=[NORMALIZED_HIERARCHY_KEY],
    group_name=STATIC_GROUP,
    description=(
        "Destatis Gemeindeverzeichnis, quarterly extract, as delivered: every "
        "Land, Kreis and Gemeinde on each contracted quarter-end, with area and "
        "population (Fortschreibung). Only the current file per quarter is "
        "online; earlier quarters must be present under data/raw/germany/destatis_gv."
    ),
)
def raw_destatis_gv(context: dg.AssetExecutionContext) -> None:
    metadata: dict[str, object] = {}
    with requests.Session() as session:
        acquired = [
            acquire_destatis_gv(session, quarter.territorial_date)
            for quarter in DESTATIS_GV_CONTRACT.quarters
        ]
    with database_connection(application_name="datlas_destatis_gv_load") as connection:
        for quarter, file in zip(DESTATIS_GV_CONTRACT.quarters, acquired):
            result = load_destatis_gv_raw(connection, quarter.territorial_date)
            metadata[quarter.territorial_date.isoformat()] = {
                "downloaded": file.downloaded,
                "sha256": file.sha256,
                "rows": result.row_count,
                "population_date": quarter.population_date.isoformat(),
            }
    context.add_output_metadata(metadata)


DESTATIS_ASSETS = [raw_destatis_gv]
