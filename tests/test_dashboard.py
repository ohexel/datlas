"""Germany map: export helper for maxima and minima, local Range server.
(Page contracts are in test_contracts.py.)"""

from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

from src.export_germany_dashboard import (
    EXPECTED_LEAD_COUNT,
    SUMMARY_FIELDS,
    summary_records,
)
from src.preview_server import RangeRequestHandler


# ---------------------------------------------------------------------------
# Values export: maxima and minima for the Höchst-/Tiefstwerte switch
# ---------------------------------------------------------------------------


def test_summary_records_keeps_maxima_and_minima_apart() -> None:
    pairs = []
    for index, _field in enumerate(SUMMARY_FIELDS):
        pairs += [float(index), index]  # value, lead hour
    rows = [("01001", "Flensburg", "01", EXPECTED_LEAD_COUNT, *pairs, 95015, 1)]
    record = summary_records(rows)["01001"]
    for index, field in enumerate(SUMMARY_FIELDS):
        assert record[field] == float(index)
        assert record[field.removesuffix("_c") + "_lead_hour"] == index
    assert record["min_temperature_area_weighted_c"] == 4.0
    assert (record["population_total"], record["gemeinde_count"]) == (95015, 1)


# ---------------------------------------------------------------------------
# Range parsing and the local preview server
# ---------------------------------------------------------------------------


def test_preview_server_answers_range_requests(tmp_path: Path) -> None:
    payload = bytes(range(256)) * 40
    (tmp_path / "tiles.pmtiles").write_bytes(payload)
    class QuietHandler(RangeRequestHandler):
        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(QuietHandler, directory=str(tmp_path))
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}/tiles.pmtiles"
    try:
        request = urllib.request.Request(base, headers={"Range": "bytes=100-163"})
        with urllib.request.urlopen(request) as response:
            assert response.status == 206
            assert response.headers["Content-Range"] == f"bytes 100-163/{len(payload)}"
            assert response.read() == payload[100:164]

        request = urllib.request.Request(base, headers={"Range": "bytes=-16"})
        with urllib.request.urlopen(request) as response:
            assert response.read() == payload[-16:]

        with urllib.request.urlopen(base) as response:  # no Range: whole file
            assert response.status == 200
            assert response.read() == payload

        request = urllib.request.Request(base, headers={"Range": f"bytes={len(payload)}-"})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        assert error.value.code == 416
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# One geography per theme (ADR 022): counts, names and tiles per version
# ---------------------------------------------------------------------------


def test_each_version_has_its_own_counts_and_tile_attribution() -> None:
    from src.export_germany_dashboard import expected_counts, tile_attribution, tiles_name

    assert expected_counts("vg250-2025-12-31") == {"lan": 16, "krs": 400, "gem": 10_949}
    assert expected_counts("vg250-2026-01-01") == {"lan": 16, "krs": 401, "gem": 10_939}
    assert tiles_name("vg250-2026-01-01") == "vg250-2026-01-01.pmtiles"
    assert tile_attribution("vg250-2022-12-31") == (
        "© GeoBasis-DE / BKG 2022 (Daten verändert), dl-de/by-2-0"
    )
    assert tile_attribution("vg250-2026-01-01").startswith("© BKG 2026 (Daten verändert), dl-de/by-2-0")


def test_counts_are_checked_against_the_theme_version() -> None:
    from src.export_germany_dashboard import check_counts

    by_level = {"lan": dict.fromkeys(range(16)), "krs": dict.fromkeys(range(400))}
    check_counts("sectors", "vg250-2025-12-31", by_level, ("lan", "krs"))
    with pytest.raises(ValueError, match="400 regions, expected 401 on vg250-2026-01-01"):
        check_counts("sectors", "vg250-2026-01-01", by_level, ("lan", "krs"))


class _Rows:
    """Stands in for a connection: answers each name query with fixed rows."""

    def __init__(self, rows: dict[str, list[tuple]]) -> None:
        self.rows = rows

    def execute(self, query: str, params: tuple) -> list[tuple]:
        for marker, rows in self.rows.items():
            if f"FROM normalized.{marker} " in query:
                return rows
        raise AssertionError(query)


def test_region_names_come_from_the_theme_version() -> None:
    from src.export_germany_dashboard import add_region_names

    connection = _Rows({
        "land": [("06", "Hessen", None, None, None)],
        "kreis": [("06415", "Hanau", "Kreisfreie Stadt", None, "06")],
        "gemeinde": [("064150000000", "Hanau", "Stadt", "06415", "06")],
    })
    by_level = {
        "sta": {"DG": {"jobs_ratio": 1.0}},
        "lan": {"06": {"jobs_ratio": 1.0}},
        "krs": {"06415": {"jobs_ratio": 1.2}},
        "gem": {"064150000000": {"jobs_ratio": 1.2}},
    }
    add_region_names(connection, "vg250-2026-01-01", by_level)
    assert by_level["krs"]["06415"] == {
        "name": "Hanau", "kreis_type": "Kreisfreie Stadt", "land_key": "06", "jobs_ratio": 1.2,
    }
    assert list(by_level["gem"]["064150000000"])[:4] == ["name", "gemeinde_type", "kreis_key", "land_key"]
    assert by_level["sta"]["DG"] == {"jobs_ratio": 1.0}  # Germany has no row in the name tables

    by_level["krs"]["06435"] = {}
    with pytest.raises(ValueError, match="krs 06435: not in geography vg250-2026-01-01"):
        add_region_names(connection, "vg250-2026-01-01", {"krs": by_level["krs"]})
