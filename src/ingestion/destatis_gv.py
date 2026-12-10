"""Destatis Gemeindeverzeichnis, quarterly extract: every Land, Kreis,
Gemeindeverband and Gemeinde on a quarter-end, with cadastral area and the
population update (Fortschreibung) on the basis of Zensus 2022.

Usage:
    uv run --env-file .env python -m src.ingestion.destatis_gv [--territorial-date 2026-09-30]

Destatis keeps only the current file per quarter of the year online
(AuszugGV<q>QAktuell.xlsx); a file of an earlier year is replaced without
notice. A quarter listed in the contract is verified against its checksum; a
downloaded file must carry the requested territorial date in its title, so a
rotated file is refused instead of being stored under the wrong date. Keep
the files under data/raw/germany/destatis_gv/: older quarters cannot be
downloaded again (ADR 022).
"""

import argparse
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator

import openpyxl
import requests
from psycopg import Connection

from src.database.connection import database_connection
from src.database.load import copy_rows
from src.ingestion.contract import DESTATIS_GV_CONTRACT, DestatisGvContract
from src.ingestion.static_raw_load import RawLoadResult, apply_raw_schema
from src.ingestion.static_sources import AcquiredFile, sha256_file


LOGGER = logging.getLogger(__name__)
TIMEOUT_SECONDS = 120
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DATE_PATTERN = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")

# Satzart -> level, and the key parts it carries as (column, digits): Land
# (2), RB (3), Kreis (4), VB (5), Gem (6). A Region (Baden-Württemberg) has a
# one-digit number in the Kreis column.
LAND, RB, KREIS, VB, GEM = (2, 2), (3, 1), (4, 2), (5, 4), (6, 3)
RECORD_TYPES: dict[str, tuple[str, tuple[tuple[int, int], ...]]] = {
    "10": ("lan", (LAND,)),
    "20": ("rb", (LAND, RB)),
    "30": ("region", (LAND, RB, (4, 1))),
    "40": ("krs", (LAND, RB, KREIS)),
    "50": ("vb", (LAND, RB, KREIS, VB)),
    "60": ("gem", (LAND, RB, KREIS, VB, GEM)),
}

RAW_COLUMNS: tuple[str, ...] = (
    "territorial_date",
    "sheet_row",
    "record_type",
    "text_code",
    "level",
    "region_key",
    "ags",
    "name",
    "area_km2",
    "population",
    "population_male",
    "population_female",
    "population_date",
    "source_path",
    "source_sha256",
    "source_url",
    "publisher",
    "license",
)


class DestatisGvContractError(ValueError):
    """The workbook does not match the structural contract."""


@dataclass(frozen=True)
class GvRow:
    sheet_row: int
    record_type: str
    text_code: str | None
    level: str
    region_key: str
    ags: str | None
    name: str
    area_km2: str | None
    population: str | None
    population_male: str | None
    population_female: str | None


@dataclass(frozen=True)
class GvWorkbook:
    territorial_date: date
    population_date: date
    rows: tuple[GvRow, ...]

    def count(self, level: str) -> int:
        return sum(1 for row in self.rows if row.level == level)


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------
def acquire_destatis_gv(
    session: requests.Session,
    territorial_date: date,
    project_root: Path = Path("."),
    contract: DestatisGvContract = DESTATIS_GV_CONTRACT,
) -> AcquiredFile:
    target = project_root / contract.path(territorial_date)
    known = contract.quarter(territorial_date)

    if target.exists():
        existing = sha256_file(target)
        if known is not None and existing != known.sha256:
            raise RuntimeError(
                f"Existing Destatis file {target} has SHA-256 {existing}, expected "
                f"{known.sha256}. Refusing to use or overwrite it."
            )
        LOGGER.info("Destatis Gemeindeverzeichnis %s already present: %s", territorial_date, target)
        return AcquiredFile(target, existing, target.stat().st_size, False)

    url = contract.url(territorial_date)
    LOGGER.info("Downloading Destatis Gemeindeverzeichnis %s from %s", territorial_date, url)
    response = session.get(url, timeout=TIMEOUT_SECONDS)
    content_type = response.headers.get("Content-Type", "")
    if response.status_code != 200 or not content_type.startswith(XLSX_CONTENT_TYPE):
        raise RuntimeError(
            f"Destatis Gemeindeverzeichnis not available: HTTP {response.status_code}, "
            f"Content-Type {content_type!r}"
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".xlsx.part")
    partial.write_bytes(response.content)
    try:
        delivered = read_workbook(partial, contract).territorial_date
        if delivered != territorial_date:
            raise RuntimeError(
                f"Destatis offers the quarter file of {delivered} online, not "
                f"{territorial_date}: only the current file per quarter is kept. "
                f"Restore the archived copy to {target}."
            )
        actual = sha256_file(partial)
        size = partial.stat().st_size
        if known is not None and (actual != known.sha256 or size != known.size_bytes):
            raise RuntimeError(
                f"Destatis Gemeindeverzeichnis {territorial_date} does not match its "
                f"contract: sha256={actual} size={size}, expected sha256={known.sha256} "
                f"size={known.size_bytes}"
            )
    except Exception:
        partial.unlink(missing_ok=True)
        raise

    partial.replace(target)
    target.with_suffix(".xlsx.acquisition.json").write_text(
        json.dumps(
            {
                "source_url": url,
                "territorial_date": territorial_date.isoformat(),
                "sha256": actual,
                "size_bytes": size,
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "terms": contract.terms,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return AcquiredFile(target, actual, size, True)


# ---------------------------------------------------------------------------
# Workbook contract and parsing
# ---------------------------------------------------------------------------
def _collapse(value: object) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _date_in(text: object, where: str) -> date:
    match = DATE_PATTERN.search(_collapse(text))
    if match is None:
        raise DestatisGvContractError(f"{where}: no date in {text!r}")
    day, month, year = (int(part) for part in match.groups())
    return date(year, month, day)


def _key_part(value: object, width: int, where: str) -> str:
    text = _collapse(value)
    if not text.isdigit() or len(text) != width:
        raise DestatisGvContractError(f"{where}: key part {value!r}, expected {width} digits")
    return text


def _number_text(value: object, where: str) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DestatisGvContractError(f"{where}: unexpected value {value!r}")
    return str(value)


def _parse_row(row: tuple, number: int) -> GvRow:
    record_type = _collapse(row[0])
    level, parts = RECORD_TYPES[record_type]
    where = f"row {number}"
    key = "".join(_key_part(row[index], width, where) for index, width in parts)
    name = _collapse(row[7])
    if not name:
        raise DestatisGvContractError(f"{where}: no name")
    is_gemeinde = level == "gem"
    return GvRow(
        sheet_row=number,
        record_type=record_type,
        text_code=_collapse(row[1]) or None,
        level=level,
        region_key=key,
        ags=key[:5] + key[9:] if is_gemeinde else None,
        name=name,
        area_km2=_number_text(row[8], where) if is_gemeinde else None,
        population=_number_text(row[9], where) if is_gemeinde else None,
        population_male=_number_text(row[10], where) if is_gemeinde else None,
        population_female=_number_text(row[11], where) if is_gemeinde else None,
    )


def read_workbook(
    path: Path, contract: DestatisGvContract = DESTATIS_GV_CONTRACT
) -> GvWorkbook:
    """Read the data sheet; raise DestatisGvContractError on any layout change."""
    with path.open("rb") as handle:
        workbook = openpyxl.load_workbook(handle, read_only=True, data_only=True)
        try:
            sheets = [name for name in workbook.sheetnames if name.startswith(contract.sheet_prefix)]
            if len(sheets) != 1:
                raise DestatisGvContractError(
                    f"expected one sheet {contract.sheet_prefix}*, found {workbook.sheetnames}"
                )
            rows = list(workbook[sheets[0]].iter_rows(values_only=True))
        finally:
            workbook.close()

    territorial_date = _date_in(rows[0][0], "title")
    header = " ".join(_collapse(cell) for cell in rows[2] if cell is not None)
    missing = [fragment for fragment in contract.header_fragments if fragment not in header]
    if missing:
        raise DestatisGvContractError(f"header lacks {missing}")
    if _date_in(rows[4][2], "Gebietsstand") != territorial_date:
        raise DestatisGvContractError("Gebietsstand row disagrees with the title")
    area_date = _date_in(rows[4][8], "area date")
    population_date = _date_in(rows[4][9], "population date")
    if area_date != population_date:
        raise DestatisGvContractError(f"area date {area_date} != population date {population_date}")

    parsed: list[GvRow] = []
    seen: set[tuple[str, str]] = set()
    finished = False
    for number, row in enumerate(rows[contract.first_data_row - 1:], contract.first_data_row):
        first = _collapse(row[0]) if row else ""
        if not first:
            continue
        if first not in RECORD_TYPES:
            finished = True  # footnotes follow the last data row
            continue
        if finished:
            raise DestatisGvContractError(f"row {number}: data after the footnotes")
        item = _parse_row(row, number)
        if (item.level, item.region_key) in seen:
            raise DestatisGvContractError(f"row {number}: duplicate {item.level} {item.region_key}")
        seen.add((item.level, item.region_key))
        parsed.append(item)
    content = GvWorkbook(territorial_date, population_date, tuple(parsed))
    if (
        content.count("lan") != 16
        or content.count("krs") < contract.min_kreise
        or content.count("gem") < contract.min_gemeinden
    ):
        raise DestatisGvContractError(
            f"implausible counts: {content.count('lan')} Länder, {content.count('krs')} "
            f"Kreise, {content.count('gem')} Gemeinden"
        )
    return content


# ---------------------------------------------------------------------------
# Raw load
# ---------------------------------------------------------------------------
def raw_rows(
    content: GvWorkbook, *, path: Path, sha256: str,
    contract: DestatisGvContract = DESTATIS_GV_CONTRACT,
) -> Iterator[tuple[object, ...]]:
    url = contract.url(content.territorial_date)
    for row in content.rows:
        yield (
            content.territorial_date,
            row.sheet_row,
            row.record_type,
            row.text_code,
            row.level,
            row.region_key,
            row.ags,
            row.name,
            row.area_km2,
            row.population,
            row.population_male,
            row.population_female,
            content.population_date,
            str(path),
            sha256,
            url,
            contract.publisher,
            contract.terms,
        )


def load_destatis_gv_raw(
    connection: Connection,
    territorial_date: date,
    project_root: Path = Path("."),
    contract: DestatisGvContract = DESTATIS_GV_CONTRACT,
) -> RawLoadResult:
    path = project_root / contract.path(territorial_date)
    sha256 = sha256_file(path)
    known = contract.quarter(territorial_date)
    if known is not None and sha256 != known.sha256:
        raise RuntimeError(f"{path} has SHA-256 {sha256}, contract expects {known.sha256}")
    content = read_workbook(path, contract)
    if content.territorial_date != territorial_date:
        raise DestatisGvContractError(
            f"{path} holds {content.territorial_date}, not {territorial_date}"
        )
    if known is not None and content.population_date != known.population_date:
        raise DestatisGvContractError(
            f"{path}: population of {content.population_date}, contract says "
            f"{known.population_date}"
        )
    apply_raw_schema(connection)
    connection.execute(
        "DELETE FROM raw.destatis_gv WHERE territorial_date = %s", (territorial_date,)
    )
    loaded = copy_rows(
        connection,
        schema="raw",
        table="destatis_gv",
        columns=RAW_COLUMNS,
        rows=raw_rows(content, path=path, sha256=sha256, contract=contract),
    )
    connection.execute("ANALYZE raw.destatis_gv")
    return RawLoadResult(
        target_table=f"raw.destatis_gv[{territorial_date.isoformat()}]",
        source_path=str(path),
        source_sha256=sha256,
        row_count=loaded.row_count,
        duration_seconds=loaded.duration_seconds,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--territorial-date", type=date.fromisoformat, action="append")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    dates = args.territorial_date or [q.territorial_date for q in DESTATIS_GV_CONTRACT.quarters]
    summary = {}
    with requests.Session() as session:
        for territorial_date in dates:
            acquired = acquire_destatis_gv(session, territorial_date)
            content = read_workbook(acquired.path)
            summary[territorial_date.isoformat()] = {
                "path": str(acquired.path),
                "sha256": acquired.sha256,
                "downloaded": acquired.downloaded,
                "population_date": content.population_date.isoformat(),
                **{level: content.count(level) for level in ("lan", "krs", "gem")},
            }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
