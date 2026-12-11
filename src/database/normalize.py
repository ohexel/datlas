"""Build the normalized Germany hierarchy and population in PostGIS."""

from dataclasses import dataclass
from pathlib import Path

from psycopg import Connection

from src.database.connection import database_connection
from datetime import date

from src.ingestion.contract import (
    CENSUS_GEOGRAPHY_VERSION,
    FORECAST_GEOGRAPHY_VERSION,
    FORECAST_POPULATION_TERRITORIAL_DATE,
    ZENSUS_CONTRACT,
    geography_version as geography,
)
from src.ingestion.static_raw_load import apply_raw_schema


NORMALIZED_SCHEMA_PATH = (
    Path(__file__).resolve().parents[2] / "sql" / "normalized_schema.sql"
)


def zensus_source_sha256s() -> list[str]:
    return [extract.csv_sha256 for extract in ZENSUS_CONTRACT.extracts]


def apply_normalized_schema(connection: Connection) -> None:
    apply_raw_schema(connection)
    connection.execute(NORMALIZED_SCHEMA_PATH.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class HierarchySummary:
    land_count: int
    kreis_count: int
    gemeinde_count: int
    unincorporated_count: int


@dataclass(frozen=True)
class PopulationSummary:
    gemeinde_count: int
    census_value_count: int
    zero_count: int
    unincorporated_without_record: int
    missing_record_count: int
    rejected_count: int
    published_row_count: int


@dataclass(frozen=True)
class PopulationUpdateSummary:
    geography_version: str
    territorial_date: str
    population_date: str
    gemeinde_count: int
    destatis_value_count: int
    missing_record_count: int
    population_total: int


def refresh_hierarchy(geography_version: str) -> HierarchySummary:
    """Build one geography version from its VG250 vintage in raw.vg250."""
    sha256 = geography(geography_version).vg250.archive_sha256
    with database_connection(application_name="datlas_hierarchy") as connection:
        apply_normalized_schema(connection)
        row = connection.execute(
            "SELECT * FROM normalized.refresh_hierarchy(%s, %s)",
            (sha256, geography_version),
        ).fetchone()
    if row is None:
        raise RuntimeError("refresh_hierarchy returned no summary")
    return HierarchySummary(*(int(value) for value in row))


def refresh_population(
    geography_version: str = CENSUS_GEOGRAPHY_VERSION,
) -> PopulationSummary:
    """Zensus 2022 population on the geography of its own Gebietsstand."""
    with database_connection(application_name="datlas_population") as connection:
        apply_normalized_schema(connection)
        row = connection.execute(
            "SELECT * FROM normalized.refresh_population(%s, %s, %s)",
            (
                geography_version,
                zensus_source_sha256s(),
                ZENSUS_CONTRACT.reference_date,
            ),
        ).fetchone()
    if row is None:
        raise RuntimeError("refresh_population returned no summary")
    return PopulationSummary(*(int(value) for value in row))


def refresh_population_update(
    geography_version: str = FORECAST_GEOGRAPHY_VERSION,
    territorial_date: date = FORECAST_POPULATION_TERRITORIAL_DATE,
) -> PopulationUpdateSummary:
    """Destatis population update on the forecast geography (ADR 022, D1 b)."""
    if not geography(geography_version).covers(territorial_date):
        raise ValueError(
            f"Destatis list {territorial_date} is not inside the verified range of "
            f"{geography_version}: its keys would be another territory"
        )
    with database_connection(application_name="datlas_population") as connection:
        apply_normalized_schema(connection)
        row = connection.execute(
            "SELECT * FROM normalized.refresh_population_update(%s, %s)",
            (geography_version, territorial_date),
        ).fetchone()
    if row is None or row[0] == 0:
        raise RuntimeError("refresh_population_update returned no summary")
    return PopulationUpdateSummary(
        geography_version=geography_version,
        territorial_date=territorial_date.isoformat(),
        population_date=row[4].isoformat(),
        gemeinde_count=int(row[0]),
        destatis_value_count=int(row[1]),
        missing_record_count=int(row[2]),
        population_total=int(row[3] or 0),
    )
