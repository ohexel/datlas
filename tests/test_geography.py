"""The geography registry (ADR 022): each reference date has exactly one
verified geography version, and an unverified date is refused rather than
put on another territory."""

import re
from datetime import date
from pathlib import Path

import pytest

from src.ingestion.contract import (
    BA_GEMEINDEDATEN_CONTRACT,
    CENSUS_GEOGRAPHY_VERSION,
    FORECAST_GEOGRAPHY_VERSION,
    GEOGRAPHY_VERSIONS,
    SECTOR_LATEST_KNOWN,
    ZENSUS_CONTRACT,
    GeographyNotVerified,
    geography_for,
    geography_version,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.contract
@pytest.mark.parametrize(
    ("reference_date", "version"),
    [
        (date(2022, 5, 15), "vg250-2022-12-31"),
        (date(2025, 1, 1), "vg250-2025-12-31"),
        (date(2025, 6, 30), "vg250-2025-12-31"),
        (date(2025, 12, 31), "vg250-2025-12-31"),
        (date(2026, 1, 1), "vg250-2026-01-01"),
        (date(2026, 3, 31), "vg250-2026-01-01"),
        (date(2026, 9, 30), "vg250-2026-01-01"),
    ],
)
def test_each_verified_date_has_its_geography(reference_date: date, version: str) -> None:
    assert geography_for(reference_date).version == version


@pytest.mark.contract
@pytest.mark.parametrize(
    "reference_date",
    [date(2022, 5, 14), date(2022, 12, 31), date(2024, 12, 31), date(2026, 10, 1)],
)
def test_an_unverified_date_is_refused(reference_date: date) -> None:
    """Hanau (ADR 022): data of an unverified date must not silently land on
    another territory."""
    with pytest.raises(GeographyNotVerified, match="Destatis"):
        geography_for(reference_date)


@pytest.mark.contract
def test_registry_is_consistent() -> None:
    versions = [g.version for g in GEOGRAPHY_VERSIONS]
    assert len(set(versions)) == len(versions)
    for geography in GEOGRAPHY_VERSIONS:
        vg250 = geography.vg250
        assert geography.version == f"vg250-{vg250.vintage.isoformat()}"
        assert geography.verified_from <= geography.verified_to
        assert re.fullmatch(r"[0-9a-f]{64}", vg250.archive_sha256)
        assert vg250.archive_path.parent.name == vg250.vintage.isoformat()
        stamp = vg250.vintage.strftime("%m-%d")
        assert f"/{vg250.vintage.year}/vg250_{stamp}." in vg250.source_url
        assert vg250.geopackage_member.endswith("DE_VG250.gpkg")
    ranges = sorted((g.verified_from, g.verified_to) for g in GEOGRAPHY_VERSIONS)
    for (_, end), (start, _) in zip(ranges, ranges[1:]):
        assert end < start, "verified ranges overlap"


@pytest.mark.contract
def test_every_loaded_source_date_has_a_geography() -> None:
    """The pinned source dates all have a verified geography."""
    assert geography_for(ZENSUS_CONTRACT.territorial_status).version == CENSUS_GEOGRAPHY_VERSION
    for vintage in BA_GEMEINDEDATEN_CONTRACT.vintages:
        geography_for(vintage.reference_date)
    geography_for(SECTOR_LATEST_KNOWN)
    geography_version(FORECAST_GEOGRAPHY_VERSION)
    assert FORECAST_GEOGRAPHY_VERSION == max(GEOGRAPHY_VERSIONS, key=lambda g: g.vg250.vintage).version


@pytest.mark.contract
def test_no_code_uses_a_single_project_geography() -> None:
    """The single GEOGRAPHY_VERSION constant caused the Hanau mistake; it must
    not come back under that name."""
    pattern = re.compile(r"(?<![A-Z_])(GEOGRAPHY_VERSION|VG250_CONTRACT)\b")
    offenders = [
        f"{path.relative_to(PROJECT_ROOT)}:{number}"
        for folder in ("src", "tests")
        for path in (PROJECT_ROOT / folder).rglob("*.py")
        if path.name != Path(__file__).name
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert offenders == []


def test_forecast_population_comes_from_a_list_of_the_forecast_territory() -> None:
    """ADR 022, D1 b: the population of the forecast geography is the Destatis
    update from a pinned Gemeinde list inside that version's verified range;
    another list would carry another territory's keys."""
    from datetime import date

    import pytest

    from src.database.normalize import refresh_population_update
    from src.ingestion.contract import (
        DESTATIS_GV_CONTRACT,
        FORECAST_GEOGRAPHY_VERSION,
        FORECAST_POPULATION_TERRITORIAL_DATE,
        geography_version,
    )

    assert geography_version(FORECAST_GEOGRAPHY_VERSION).covers(FORECAST_POPULATION_TERRITORIAL_DATE)
    quarter = DESTATIS_GV_CONTRACT.quarter(FORECAST_POPULATION_TERRITORIAL_DATE)
    assert quarter is not None and quarter.population_date == date(2025, 12, 31)
    with pytest.raises(ValueError, match="another territory"):
        refresh_population_update(FORECAST_GEOGRAPHY_VERSION, date(2025, 12, 31))
