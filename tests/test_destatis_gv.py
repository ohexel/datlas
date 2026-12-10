"""Destatis Gemeindeverzeichnis: contract and workbook parsing (no database)."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import openpyxl
import pytest

from src.ingestion.contract import (
    CENSUS_GEOGRAPHY_VERSION,
    DESTATIS_GV_CONTRACT,
    GEOGRAPHY_VERSIONS,
)
from src.ingestion.destatis_gv import (
    XLSX_CONTENT_TYPE,
    DestatisGvContractError,
    acquire_destatis_gv,
    read_workbook,
)

TITLE = "Gemeinden in Deutschland nach Fläche, Bevölkerung und Postleitzahl am 31.03.2026 (1. Quartal)"
HEADER = (
    "Satzart", "Textkennzeichen", "Amtlicher Regionalschlüssel (ARS)", None, None, None, None,
    "Gemeindename", "Fläche km2 1)", "Bevölkerung auf Grundlage des Zensus 20222)",
)
DATES = (None, None, "Gebietsstand am 31.03.2026 (1. Quartal)", None, None, None, None, None,
         "31.12.2024 (Jahr)", "31.12.2024 (Jahr)")


SMALL = replace(DESTATIS_GV_CONTRACT, min_kreise=2, min_gemeinden=3)
GEMEINDEN = [
    ("60", "61", "06", "4", "15", "0000", "000", "Hanau", 76.28, 97956, 47500, 50456),
    ("60", "64", "06", "4", "35", "0001", "001", "Gemeinde A", 10.5, 1000, 490, 510),
    ("60", "64", "06", "4", "35", "0001", "002", "Gemeinde B", 12.0, 2000, 990, 1010),
]


def _workbook(path: Path, *, header: tuple = HEADER, extra: tuple = ()) -> Path:
    workbook = openpyxl.Workbook()
    workbook.active.title = "Inhalt"
    sheet = workbook.create_sheet("Onlineprodukt_Gemeinden31032026")
    for row in ((TITLE,), (), header, (None, None, "Land", "RB", "Kreis", "VB", "Gem"), DATES, ()):
        sheet.append(row)
    for land in range(1, 17):
        sheet.append(("10", None, f"{land:02d}", None, None, None, None, f"Land {land}"))
    sheet.append(("30", None, "08", "1", "1", None, None, "Region Stuttgart"))
    sheet.append(("40", "41", "06", "4", "15", None, None, "Hanau"))
    sheet.append(("40", "44", "06", "4", "35", None, None, "Main-Kinzig-Kreis"))
    sheet.append(("50", "54", "06", "4", "35", "0001", None, "Verband"))
    for row in (*GEMEINDEN, *extra):
        sheet.append(row)
    sheet.append(())
    sheet.append(("1) Footnote",))
    workbook.save(path)
    return path


def test_quarter_urls_follow_the_quarter_of_the_year() -> None:
    urls = [DESTATIS_GV_CONTRACT.url(q.territorial_date) for q in DESTATIS_GV_CONTRACT.quarters]
    assert [u.split("AuszugGV")[1][:1] for u in urls] == ["4", "1", "2", "3"]


def test_every_geography_after_the_census_ends_on_a_contracted_quarter() -> None:
    quarters = {q.territorial_date for q in DESTATIS_GV_CONTRACT.quarters}
    for geography in GEOGRAPHY_VERSIONS:
        if geography.version != CENSUS_GEOGRAPHY_VERSION:
            assert geography.verified_to in quarters, geography.version


def test_population_dates_are_year_ends_before_the_territorial_date() -> None:
    for quarter in DESTATIS_GV_CONTRACT.quarters:
        assert (quarter.population_date.month, quarter.population_date.day) == (12, 31)
        assert quarter.population_date < quarter.territorial_date


def test_keys_without_geometry_are_gemeinde_keys() -> None:
    assert all(len(key) == 12 and key.isdigit() for key in DESTATIS_GV_CONTRACT.keys_without_geometry)


def test_read_workbook_parses_levels_keys_and_dates(tmp_path: Path) -> None:
    content = read_workbook(_workbook(tmp_path / "gv.xlsx"), SMALL)
    assert content.territorial_date == date(2026, 3, 31)
    assert content.population_date == date(2024, 12, 31)
    assert [content.count(level) for level in ("lan", "region", "krs", "vb", "gem")] == [16, 1, 2, 1, 3]
    hanau = next(row for row in content.rows if row.level == "gem")
    assert (hanau.region_key, hanau.ags, hanau.area_km2, hanau.population) == (
        "064150000000", "06415000", "76.28", "97956")
    assert next(row for row in content.rows if row.level == "region").region_key == "0811"
    verband = next(row for row in content.rows if row.level == "vb")
    assert (verband.region_key, verband.area_km2) == ("064350001", None)


def test_read_workbook_refuses_a_changed_header(tmp_path: Path) -> None:
    header = HEADER[:8] + ("Fläche", "Einwohner")
    with pytest.raises(DestatisGvContractError, match="header lacks"):
        read_workbook(_workbook(tmp_path / "gv.xlsx", header=header), SMALL)


def test_read_workbook_refuses_a_malformed_key(tmp_path: Path) -> None:
    bad = ("60", "61", "06", "4", "5", "0000", "001", "Kurzer Kreis", 1.0, 1, 1, 0)
    with pytest.raises(DestatisGvContractError, match="expected 2 digits"):
        read_workbook(_workbook(tmp_path / "gv.xlsx", extra=(bad,)), SMALL)


def test_read_workbook_refuses_a_text_value(tmp_path: Path) -> None:
    bad = ("60", "64", "06", "4", "35", "0001", "003", "Gemeinde C", "1,0", 1, 1, 0)
    with pytest.raises(DestatisGvContractError, match="unexpected value"):
        read_workbook(_workbook(tmp_path / "gv.xlsx", extra=(bad,)), SMALL)


def test_read_workbook_refuses_duplicates(tmp_path: Path) -> None:
    with pytest.raises(DestatisGvContractError, match="duplicate"):
        read_workbook(_workbook(tmp_path / "gv.xlsx", extra=GEMEINDEN[:1]), SMALL)


def test_read_workbook_refuses_data_after_the_footnotes(tmp_path: Path) -> None:
    path = _workbook(tmp_path / "gv.xlsx")
    workbook = openpyxl.load_workbook(path)
    workbook.worksheets[1].append(("60", "64", "06", "4", "35", "0001", "009", "Spät", 1.0, 1, 1, 0))
    workbook.save(path)
    with pytest.raises(DestatisGvContractError, match="after the footnotes"):
        read_workbook(path, SMALL)


def test_read_workbook_refuses_implausible_counts(tmp_path: Path) -> None:
    with pytest.raises(DestatisGvContractError, match="implausible counts"):
        read_workbook(_workbook(tmp_path / "gv.xlsx"))


class _Response:
    def __init__(self, content: bytes) -> None:
        self.status_code = 200
        self.headers = {"Content-Type": XLSX_CONTENT_TYPE}
        self.content = content


class _Session:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def get(self, url: str, timeout: int) -> _Response:
        return _Response(self.content)


def test_acquire_refuses_a_file_of_another_quarter(tmp_path: Path) -> None:
    # Destatis has replaced the Q4 file of 2025 by a newer one: the download
    # must not be stored as 31.12.2025.
    delivered = _workbook(tmp_path / "delivered.xlsx").read_bytes()
    root = tmp_path / "project"
    with pytest.raises(RuntimeError, match="not 2025-12-31"):
        acquire_destatis_gv(_Session(delivered), date(2025, 12, 31), root, SMALL)
    assert not any(root.rglob("*.xlsx*"))


def test_acquire_stores_an_uncontracted_quarter_with_its_metadata(tmp_path: Path) -> None:
    delivered = _workbook(tmp_path / "delivered.xlsx").read_bytes()
    contract = replace(SMALL, quarters=())
    acquired = acquire_destatis_gv(_Session(delivered), date(2026, 3, 31), tmp_path, contract)
    assert acquired.downloaded and acquired.path == tmp_path / contract.path(date(2026, 3, 31))
    assert acquired.path.with_suffix(".xlsx.acquisition.json").exists()
