"""Germany layer, third theme: employees by sector (BA Regionalreport per Kreis,
BA WZ booklets per Land).

Synthetic workbooks with the delivered layouts drive the parser tests and,
inside a rolled-back transaction, the raw load, the refresh and the check
functions. Their numbers are consistent: sections add up to the Kreis
total, the Kreise to the Land, and the Land's WZ divisions to the same
groups as its Kreise. Kreis 99002 has suppressed cells.
"""

from datetime import date

import openpyxl
import pytest

from src.ingestion.ba_sectors import (
    BaSectorContractError,
    PoliteClient,
    REGIONALREPORT_COLUMNS,
    WZ_COLUMNS,
    read_regionalreport,
    read_wz_heft,
    regionalreport_rows,
    wz_rows,
)
from src.ingestion.contract import BA_REGIONALREPORT_CONTRACT


FILE_DATE = date(1999, 3, 31)  # no real quarter uses it
QUARTER_LABELS = ["Mrz. 99", "Dez. 98", "Sep. 98", "Jun. 98", "Mrz. 98"]
FIXTURE = "fixture-sec"
FIXTURE_QUARTERS = [date(1998, 3, 31), date(1998, 6, 30), date(1998, 9, 30),
                    date(1998, 12, 31), date(1999, 3, 31)]
# Table 2.3 values per position (see the contract's sector_rows).
KREIS_A = [100, 1, 2, 30, 5, 20, 5, 3, 10, 4, 2, 3, 1, 5, 8, 6, 2, 6, 5, 10, 7, 3, 0, 1, 35, 64]
KREIS_B = [50, "*", 1, 20, 2, 15, 3, 2, 6, 2, 1, 1, 1, 3, 3, "*", "*", 2, 2, 3, 2, 1, 0, "*", 23, 27]
LAND_TOTAL = 150
# WZ booklet of the Land (and of Germany, which here has only this Land):
# groups as in the Kreise: consumer 7, metal/electrical/steel 35,
# intermediate 8; other divisions 100.
WZ_DIVISIONS = {"01": 100, "10": 7, "20": 8, "24": 5, "28": 10, "29": 20}
WZ_GROUPS = {"241": 3}


def _imprint(workbook, fields: dict[str, str]) -> None:
    sheet = workbook.active
    sheet.title = "Impressum"
    sheet.cell(row=4, column=1, value="Impressum")
    for offset, (name, value) in enumerate(fields.items()):
        sheet.cell(row=6 + offset, column=1, value=f"{name}:")
        sheet.cell(row=6 + offset, column=2, value=value)


def _quarter_header(sheet, labels=QUARTER_LABELS) -> None:
    sheet.cell(row=7, column=1, value="Merkmale")
    for column, label in enumerate(labels, start=4):
        sheet.cell(row=8, column=column, value=label)
        sheet.cell(row=10, column=column, value=column - 3)


def build_regionalreport(path, kreis_key, values, *, berichtsmonat="31. März 1999",
                         region=None, labels=QUARTER_LABELS, swap_rows=False, older=None):
    """older: the value of every cell of the four older quarters (e.g. 'x'
    for a Kreis that did not exist yet, as in Hanau's file for 2026)."""
    workbook = openpyxl.Workbook()
    _imprint(workbook, {
        "Produkt-ID": "709",
        "Region": region or f"Fixkreis ({kreis_key})",
        "Berichtsmonat": berichtsmonat,
    })
    table = workbook.create_sheet("Tabelle 2.3")
    _quarter_header(table, labels)
    rows = list(BA_REGIONALREPORT_CONTRACT.sector_rows)
    if swap_rows:
        rows[1], rows[2] = rows[2], rows[1]
    row_number = 11
    for position, (code, _, label) in enumerate(rows):
        if position == len(rows) - 3:
            table.cell(row=row_number, column=1, value="davon nach Sektoren:")
            row_number += 1
        table.cell(row=row_number, column=1, value=code or None)
        table.cell(row=row_number, column=2, value=label)
        for column in range(4, 9):
            value = values[position] if older is None or column == 4 else older
            table.cell(row=row_number, column=column, value=value)
        row_number += 1
    table.cell(row=row_number + 1, column=1, value="1) Anteil an der jeweiligen Gesamtsumme")
    totals = workbook.create_sheet("Tabelle 2.1")
    _quarter_header(totals, labels)
    row_number = 11
    for region_label, total in (
        (region or f"Fixkreis ({kreis_key})", values[0]),
        ("Bundesland Fixland", LAND_TOTAL),
        ("Deutschland", LAND_TOTAL),
    ):
        totals.cell(row=row_number, column=1, value=region_label)
        totals.cell(row=row_number + 1, column=1, value="Insgesamt")
        for column in range(4, 9):
            own = region_label.endswith(f"({kreis_key})")
            value = total if older is None or column == 4 or not own else older
            totals.cell(row=row_number + 1, column=column, value=value)
        row_number += 2
    workbook.save(path)
    return path


def build_wz_heft(path, region_name, *, stichtag="31. März 1999", duplicate=False):
    workbook = openpyxl.Workbook()
    _imprint(workbook, {"Region": region_name, "Stichtag": stichtag})
    sheet = workbook.create_sheet("SVB - Tabelle I")
    for column in range(2, 13):
        sheet.cell(row=11, column=column, value=column - 1)
    rows = [("Insgesamt", LAND_TOTAL), ("davon:", None)]
    # Every manufacturing division (10-33), as in a real booklet; 0 where unused.
    for code in sorted({*WZ_DIVISIONS, *WZ_GROUPS, *(f"{n}" for n in range(10, 34))}):
        rows.append((f"{code} Wirtschaftszweig {code}", WZ_DIVISIONS.get(code, WZ_GROUPS.get(code, 0))))
    if duplicate:
        rows.append(("10 Wirtschaftszweig 10", 1))
    rows.append(("XX Keine Angabe", 0))
    for offset, (label, value) in enumerate(rows):
        sheet.cell(row=12 + offset, column=1, value=label)
        if value is not None:
            for column in range(2, 13):
                sheet.cell(row=12 + offset, column=column, value=value)
    sheet.cell(row=14 + len(rows), column=1, value="*) Aus Datenschutzgründen")
    workbook.save(path)
    return path


# ---------------------------------------------------------------------------
# Parsers and structural contracts
# ---------------------------------------------------------------------------
@pytest.mark.contract
def test_regionalreport_parser_reads_five_quarters_and_keeps_suppression(tmp_path) -> None:
    rows = read_regionalreport(
        build_regionalreport(tmp_path / "r.xlsx", "99002", KREIS_B), "99002", FILE_DATE
    )
    table = [row for row in rows if row.table_name == "2.3"]
    assert len(table) == len(BA_REGIONALREPORT_CONTRACT.sector_rows) * 5
    assert {row.quarter_date for row in table} == {
        date(1999, 3, 31), date(1998, 12, 31), date(1998, 9, 30), date(1998, 6, 30), date(1998, 3, 31)
    }
    assert [row.value for row in table if row.row_code == "782.783"] == ["*"] * 5
    assert {row.region_label for row in rows if row.table_name == "2.1"} == {
        "Fixkreis (99002)", "Bundesland Fixland", "Deutschland"
    }


@pytest.mark.contract
def test_regionalreport_parser_keeps_not_meaningful_quarters(tmp_path) -> None:
    """Hanau (06415) became kreisfrei on 1 Jan 2026; its first file marks the
    four quarters before that 'x' (Nachweis ist nicht sinnvoll). The parser
    keeps the sign; other text still fails."""
    rows = read_regionalreport(
        build_regionalreport(tmp_path / "r.xlsx", "99003", KREIS_A, older="x"), "99003", FILE_DATE
    )
    table = [row for row in rows if row.table_name == "2.3" and row.row_code == "Insgesamt"]
    assert [(row.quarter_date, row.value) for row in table] == [
        (date(1999, 3, 31), "100"), (date(1998, 12, 31), "x"), (date(1998, 9, 30), "x"),
        (date(1998, 6, 30), "x"), (date(1998, 3, 31), "x"),
    ]
    with pytest.raises(BaSectorContractError, match="unexpected value"):
        read_regionalreport(
            build_regionalreport(tmp_path / "s.xlsx", "99003", KREIS_A, older="-"), "99003", FILE_DATE
        )


@pytest.mark.contract
def test_sector_quarters_go_to_the_geography_of_their_date() -> None:
    """ADR 022: the 2025 quarters of a file are on the 400 Kreise of 2025
    (Main-Kinzig still with Hanau), 31 Mar 2026 on the 401 Kreise of 2026; a
    quarter no version covers is refused, not put on another territory."""
    from src.database.indicators import sector_quarter_versions
    from src.ingestion.contract import GeographyNotVerified

    class Rows:
        def __init__(self, quarters):
            self.quarters = quarters

        def execute(self, query):
            return [(q,) for q in self.quarters]

    quarters = [date(2025, 3, 31), date(2025, 6, 30), date(2025, 9, 30), date(2025, 12, 31),
                date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]
    versions = sector_quarter_versions(Rows(quarters))
    assert [versions[q] for q in quarters] == ["vg250-2025-12-31"] * 4 + ["vg250-2026-01-01"] * 3
    with pytest.raises(GeographyNotVerified):
        sector_quarter_versions(Rows([*quarters, date(2026, 12, 31)]))


@pytest.mark.contract
def test_no_territorial_change_is_pinned_as_a_source_discrepancy() -> None:
    """The Hessen gap of 31 Mar 2026 was Hanau, not the BA: with each quarter
    on its own geography the list of reviewed discrepancies is empty."""
    from src.ingestion.contract import SECTOR_SOURCE_DISCREPANCIES

    assert SECTOR_SOURCE_DISCREPANCIES == ()


@pytest.mark.contract
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"berichtsmonat": "31. Dezember 1998"}, "Berichtsmonat"),
        ({"region": "Anderer Kreis (99009)"}, "expected Kreis 99001"),
        ({"swap_rows": True}, "Table 2.3 rows"),
        ({"labels": ["Mrz. 99", "Sep. 98", "Jun. 98", "Mrz. 98", "Dez. 97"]}, "quarters"),
    ],
)
def test_regionalreport_parser_refuses_layout_changes(tmp_path, change, message) -> None:
    path = build_regionalreport(tmp_path / "r.xlsx", "99001", KREIS_A, **change)
    with pytest.raises(BaSectorContractError, match=message):
        read_regionalreport(path, "99001", FILE_DATE)


@pytest.mark.contract
def test_wz_parser_reads_codes_and_refuses_changes(tmp_path) -> None:
    booklet = read_wz_heft(build_wz_heft(tmp_path / "w.xlsx", "Fixland"), FILE_DATE)
    codes = {row.wz_code: row.values[0] for row in booklet.rows}
    assert codes["total"] == "150" and codes["241"] == "3" and codes["XX"] == "0"
    assert booklet.region_name == "Fixland"
    with pytest.raises(BaSectorContractError, match="Stichtag"):
        read_wz_heft(build_wz_heft(tmp_path / "a.xlsx", "Fixland", stichtag="30. Juni 1999"), FILE_DATE)
    with pytest.raises(BaSectorContractError, match="duplicate"):
        read_wz_heft(build_wz_heft(tmp_path / "b.xlsx", "Fixland", duplicate=True), FILE_DATE)


# ---------------------------------------------------------------------------
# Considerate HTTP client
# ---------------------------------------------------------------------------
class _Response:
    def __init__(self, status: int, headers: dict | None = None):
        self.status_code = status
        self.headers = headers or {}


class _Session:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.calls = 0

    def request(self, method, url, timeout, allow_redirects):
        self.calls += 1
        status = self.statuses.pop(0)
        return status if isinstance(status, _Response) else _Response(status)


@pytest.mark.contract
def test_ba_client_is_considerate_and_stops_on_rate_limits(monkeypatch, tmp_path) -> None:
    # Ole's requirement: be considerate to public APIs. Observed on 14 Nov
    # 2026: the BA answers a second full download with HTTP 429, without
    # Retry-After, and keeps doing so for minutes.
    import src.ingestion.ba_sectors as module
    from src.ingestion.ba_sectors import BaRateLimited, cooldown_until

    clock = {"now": 0.0}
    sleeps: list[float] = []
    monkeypatch.setattr(module.time, "monotonic", lambda: clock["now"])

    def sleep(seconds):
        sleeps.append(round(seconds, 2))
        clock["now"] += seconds

    monkeypatch.setattr(module.time, "sleep", sleep)
    cooldown = tmp_path / "ba_rate_limit.json"

    # One request at a time, with a pause between requests (none before the first).
    client = PoliteClient(_Session([200, 200]), pause_seconds=3.0, cooldown_path=cooldown)
    client.request("GET", "a")
    client.request("GET", "b")
    assert sleeps == [3.0]

    # 5xx: short waits; 429 with Retry-After: the server's wait.
    sleeps.clear()
    session = _Session([503, _Response(429, {"Retry-After": "7"}), 200])
    client = PoliteClient(session, pause_seconds=0, backoff_seconds=(10.0, 30.0), cooldown_path=cooldown)
    assert client.request("GET", "u").status_code == 200
    assert session.calls == 3 and sleeps == [10.0, 7.0]

    # 429 without Retry-After: minutes between attempts, then a recorded
    # cool-down and a clear stop instead of a returned error page.
    sleeps.clear()
    session = _Session([429, 429, 429, 429])
    client = PoliteClient(session, pause_seconds=0, rate_limit_waits=(60.0, 300.0, 900.0),
                          cooldown_seconds=3600.0, cooldown_path=cooldown)
    with pytest.raises(BaRateLimited, match="run again after"):
        client.request("GET", "u")
    assert session.calls == 4 and sleeps == [60.0, 300.0, 900.0]
    assert cooldown_until(cooldown) is not None

    # Any later client (the other raw asset, the sensor, the next run) sends
    # nothing while the cool-down lasts.
    later = _Session([200])
    with pytest.raises(BaRateLimited, match="no requests before"):
        PoliteClient(later, pause_seconds=0, cooldown_path=cooldown).request("GET", "u")
    assert later.calls == 0

    # A run never exceeds its request budget.
    budget = _Session([200, 200, 200])
    client = PoliteClient(budget, pause_seconds=0, max_requests=2, cooldown_path=tmp_path / "other.json")
    client.request("GET", "a")
    client.request("GET", "b")
    with pytest.raises(BaRateLimited, match="budget"):
        client.request("GET", "c")
    assert budget.calls == 2


@pytest.mark.contract
def test_run_sectors_and_sensor_respect_an_active_cooldown(monkeypatch, tmp_path) -> None:
    import dagster as dg

    import src.run_sectors as run
    from src.dagster_pipeline.sensors import ba_sectors as sensor
    from src.ingestion.ba_sectors import _record_cooldown

    _record_cooldown(tmp_path / "data/raw/germany/ba_rate_limit.json", 600, "u")
    monkeypatch.setattr(run, "ensure_dagster_home", lambda root: None)
    monkeypatch.setattr(run, "execute_job", lambda *a, **k: pytest.fail("job must not start"))
    with pytest.raises(run.SectorRunRateLimited, match="Run the same command again after"):
        run.run_sectors(date(2026, 3, 31), project_root=tmp_path)

    monkeypatch.setattr(sensor, "cooldown_until", lambda: run.cooldown_until(tmp_path / "data/raw/germany/ba_rate_limit.json"))
    monkeypatch.setattr(sensor, "latest_loaded_file_date", lambda: pytest.fail("no lookup during a cool-down"))
    assert isinstance(sensor.ba_sectors_release_sensor(dg.build_sensor_context()), dg.SkipReason)


@pytest.mark.contract
def test_sector_totals_accept_only_documented_gaps_and_unassigned_employees() -> None:
    """Rules of check 14 (ba_sector_source_totals), on synthetic rows:
    a reviewed gap between a Land and its Kreise passes only at its documented
    size (ADR 020), Germany may exceed the Länder only by employees not
    assignable to a Land (Gemeindedaten row, ADR 020). Without a documented
    gap, a Land whose Kreise fall short fails: the Hessen case of 31 Mar 2026
    when Hanau's file is missing (ADR 022)."""
    from src.dagster_pipeline.checks.sectors import evaluate_sector_totals
    from src.ingestion.contract import SectorSourceDiscrepancy

    q = date(2026, 3, 31)
    documented = (SectorSourceDiscrepancy(q, "06", "06435", 50, "Hinweis"),)

    def failures(*rows):
        return evaluate_sector_totals(list(rows), documented, max_unassigned_share=1e-4).failures

    # comparison, region, item, quarter, published, summed, suppressed parts
    assert failures(("kreise_to_land", "06", "total", q, 1050, 1000, 0)) == []      # documented gap
    assert failures(("kreise_to_land", "06", "total", q, 1060, 1000, 0))            # other size
    assert failures(("kreise_to_land", "07", "total", q, 1050, 1000, 0))            # undocumented Land
    assert failures(("kreise_to_land", "06", "total", date(2025, 12, 31), 1050, 1000, 0))  # other quarter
    # The contract's own list: Hessen 31 Mar 2026 adds up only with Hanau.
    assert evaluate_sector_totals([("kreise_to_land", "06", "total", q, 2_768_965, 2_768_965, 0)]).failures == []
    assert evaluate_sector_totals([("kreise_to_land", "06", "total", q, 2_768_965, 2_721_316, 0)]).failures

    germany = ("laender_to_germany", "DG", "total", q)
    assert failures((*germany, 100_000, 99_995, 0)) == []        # 5 unassigned: within 0.01 %
    assert failures((*germany, 100_000, 99_980, 0))              # 20: above 0.01 %
    assert failures((*germany, 99_990, 100_000, 0))              # Germany below the Länder

    wz_total = ("wz_laender_to_germany", "DG", "total", q, 100_000, 99_995, 0)
    assert failures(wz_total, ("wz_laender_to_germany", "DG", "25", q, 1003, 1000, 0)) == []
    assert failures(wz_total, ("wz_laender_to_germany", "DG", "25", q, 1006, 1000, 0))  # > total gap

    # Suppressed parts: a bound, not equality; both sides suppressed: skipped.
    assert failures(("kreise_group_vs_wz", "08", "wz_sum_c", q, 900, 850, 1)) == []
    assert failures(("kreise_group_vs_wz", "08", "wz_sum_c", q, 800, 850, 1))
    result = evaluate_sector_totals([("kreise_group_vs_wz", "08", "wz_sum_c", q, None, 850, 2)], documented)
    assert result.failures == [] and result.not_comparable["kreise_group_vs_wz"] == 1


@pytest.mark.contract
def test_sector_sensor_requests_the_next_quarter_once_both_products_exist(monkeypatch) -> None:
    import dagster as dg

    from src.dagster_pipeline.sensors import ba_sectors as sensor

    monkeypatch.setattr(sensor, "latest_loaded_file_date", lambda: date(2026, 3, 31))
    monkeypatch.setattr(sensor, "quarter_is_published", lambda client, day: False)
    assert isinstance(sensor.ba_sectors_release_sensor(dg.build_sensor_context()), dg.SkipReason)
    asked = []
    monkeypatch.setattr(sensor, "quarter_is_published", lambda client, day: asked.append(day) or True)
    request = sensor.ba_sectors_release_sensor(dg.build_sensor_context())
    assert asked == [date(2026, 6, 30)]
    assert request.run_key == "ba_sectors:2026-06-30"
    assert {op["config"]["file_date"] for op in request.run_config["ops"].values()} == {"2026-06-30"}


# ---------------------------------------------------------------------------
# Export and page
# ---------------------------------------------------------------------------
@pytest.mark.contract
def test_sector_record_leaves_out_what_the_level_does_not_publish() -> None:
    from src.export_germany_dashboard import SECTOR_GROUPS, SECTOR_MEASURES, sector_record

    def row(level, statuses, share, share_status, bases=(None,) * 4, note=None):
        values = []
        for name in SECTOR_MEASURES:
            status = statuses.get(name, "value")
            values += [10.0 if status == "value" else None, status]
        return (level, "99001", FILE_DATE, *values, share, share_status, *bases, note)

    kreis = sector_record(row("krs", {m: "not_published_at_level" for m in
                                      ("motor_vehicles", "machinery", "chemicals", "steel")},
                              0.2, "value", note="Hinweis"))
    assert "motor_vehicles" not in kreis and kreis["metal_electrical_steel"] == 10
    assert kreis["quality_note"] == "Hinweis" and "basis" not in kreis
    land = sector_record(row("lan", {"metal_electrical_steel": "suppressed"}, None, "suppressed",
                             bases=("sum_of_divisions", "sum_of_kreise", None, None)))
    assert land["metal_electrical_steel"] is None
    assert land["status"] == {"metal_electrical_steel": "suppressed"}
    assert land["basis"] == {"manufacturing": "sum_of_divisions", "metal_electrical_steel": "sum_of_kreise"}
    assert len(SECTOR_GROUPS) == 4
    with pytest.raises(ValueError):
        sector_record(row("krs", {}, 0.2, "suppressed"))


@pytest.mark.contract
def test_page_offers_the_sector_theme_and_states_its_limits() -> None:
    from src.export_germany_dashboard import DASHBOARD_SOURCE

    html = (DASHBOARD_SOURCE / "index.html").read_text(encoding="utf-8")
    script = (DASHBOARD_SOURCE / "app.js").read_text(encoding="utf-8")
    assert 'type="radio" name="theme" value="sectors"' in html
    assert "keine Branchenzahlen" in html
    assert "nur für Länder veröffentlicht" in script
    assert "data/sectors.json" in script


# ---------------------------------------------------------------------------
# Integration: synthetic workbooks through raw, refresh and checks
# ---------------------------------------------------------------------------
@pytest.mark.integration
def test_sector_refresh_and_checks_on_a_fixture_land(tmp_path) -> None:
    from src.database.connection import database_connection
    from src.database.load import copy_rows
    from src.ingestion.ba_sectors import apply_sector_schema
    from src.database.indicators import sector_row_indicators, upsert_sector_catalogue

    reports = {
        "99001": build_regionalreport(tmp_path / "a.xlsx", "99001", KREIS_A),
        "99002": build_regionalreport(tmp_path / "b.xlsx", "99002", KREIS_B),
    }
    booklets = {"99": build_wz_heft(tmp_path / "l.xlsx", "Fixland"),
                "d": build_wz_heft(tmp_path / "d.xlsx", "Deutschland")}
    square = "SRID=3035;MULTIPOLYGON(((4500000 3200000,4501000 3200000,4501000 3201000,4500000 3201000,4500000 3200000)))"

    with database_connection(application_name="datlas_sector_test") as connection:
        with connection.transaction(force_rollback=True):
            apply_sector_schema(connection)
            connection.execute(
                "INSERT INTO normalized.land VALUES (%s,'99','Fixland',%s,2e6,'f')", (FIXTURE, square)
            )
            for kreis in reports:
                connection.execute(
                    "INSERT INTO normalized.kreis VALUES (%s,%s,'99',%s,'Kreis',NULL,%s,1e6,'f')",
                    (FIXTURE, kreis, f"Kreis {kreis}", square),
                )
            copy_rows(connection, schema="raw", table="ba_regionalreport",
                      columns=REGIONALREPORT_COLUMNS,
                      rows=(row for key, path in reports.items()
                            for row in regionalreport_rows(path, key, FILE_DATE)))
            from src.ingestion.contract import BA_WZ_HEFT_CONTRACT
            from dataclasses import replace
            fixture_contract = replace(BA_WZ_HEFT_CONTRACT, regions={"99": "99", "d": "DG"})
            copy_rows(connection, schema="raw", table="ba_wz_heft", columns=WZ_COLUMNS,
                      rows=(row for code, path in booklets.items()
                            for row in wz_rows(path, code, FILE_DATE, fixture_contract)))
            upsert_sector_catalogue(connection)
            connection.execute("ANALYZE raw.ba_regionalreport")
            connection.execute(
                "SELECT * FROM normalized.refresh_ba_sectors(%s, %s, %s)",
                (FIXTURE_QUARTERS, [FIXTURE] * len(FIXTURE_QUARTERS), sector_row_indicators()),
            ).fetchall()
            values = {
                (level, key, code, quarter): (value, status)
                for level, key, code, quarter, value, status in connection.execute(
                    """
                    SELECT level, region_key, indicator_code, reference_date, value, value_status
                    FROM normalized.indicator_value
                    WHERE geography_version = %s AND reference_date BETWEEN '1998-01-01' AND '1999-12-31'
                    """,
                    (FIXTURE,),
                )
            }
            identities = connection.execute(
                "SELECT * FROM normalized.check_ba_sector_identities(%s)", (FILE_DATE,)
            ).fetchall()
            totals = connection.execute(
                "SELECT * FROM normalized.check_ba_sector_totals(%s)", (FILE_DATE,)
            ).fetchall()

    quarter = date(1999, 3, 31)
    assert values[("krs", "99001", "sector_c_metal_electrical_steel", quarter)] == (20.0, "value")
    assert values[("krs", "99002", "sector_temporary_agency", quarter)] == (None, "suppressed")
    assert values[("krs", "99002", "sector_total", date(1998, 3, 31))] == (50.0, "value")
    assert values[("lan", "99", "wz_29", quarter)] == (20.0, "value")
    assert values[("sta", "DG", "wz_241", quarter)] == (3.0, "value")
    assert ("krs", "99001", "wz_29", quarter) not in values  # Land-only indicator
    assert identities == []
    by_comparison: dict[str, list] = {}
    for comparison, key, item, day, published, summed, suppressed in totals:
        if day.year > 1999:
            continue  # real quarters loaded in the database; their rules are in the Dagster check
        by_comparison.setdefault(comparison, []).append((key, item, published, summed, suppressed))
        if suppressed:
            assert published >= summed, (comparison, key, item)
        else:
            assert published == summed, (comparison, key, item)
    assert {"kreise_to_land", "laender_to_germany", "land_report_vs_wz", "kreise_group_vs_wz",
            "wz_divisions_to_total", "wz_laender_to_germany"} <= set(by_comparison)
    groups = {item: (published, summed) for key, item, published, summed, _ in by_comparison["kreise_group_vs_wz"]}
    assert groups["wz_sum_metal_electrical_steel"] == (35, 35)
    assert groups["wz_sum_c"] == (50, 50)


@pytest.mark.integration
def test_sector_refresh_puts_each_quarter_on_its_geography(tmp_path) -> None:
    """ADR 022 on fixture geographies: 1998 has Kreise 99001 and 99002, 1999
    adds 99003 (like Hanau in 2026). 99003's file has 'x' for 1998: no rows
    there, a value for 1999. 'x' for a Kreis the geography has becomes
    not_reported (source_not_meaningful). A real value for a Kreis outside
    its quarter's geography stops the refresh. A second refresh moves a
    quarter's rows to the new version instead of copying them."""
    import psycopg

    from src.database.connection import database_connection
    from src.database.load import copy_rows
    from src.ingestion.ba_sectors import apply_sector_schema
    from src.database.indicators import sector_row_indicators, upsert_sector_catalogue

    old, new = "fixture-sec-1998", "fixture-sec-1999"
    reports = {
        "99001": build_regionalreport(tmp_path / "a.xlsx", "99001", KREIS_A),
        "99003": build_regionalreport(tmp_path / "c.xlsx", "99003", KREIS_A, older="x"),
    }
    square = "SRID=3035;MULTIPOLYGON(((4500000 3200000,4501000 3200000,4501000 3201000,4500000 3201000,4500000 3200000)))"
    versions = [old] * 4 + [new]

    def refresh(connection, mapping):
        return connection.execute(
            "SELECT * FROM normalized.refresh_ba_sectors(%s, %s, %s)",
            (FIXTURE_QUARTERS, mapping, sector_row_indicators()),
        ).fetchall()

    def stored(connection):
        return {
            (version, key, quarter): (value, status, reason)
            for version, key, quarter, value, status, reason in connection.execute(
                """
                SELECT geography_version, region_key, reference_date, value, value_status, status_reason
                FROM normalized.indicator_value
                WHERE level = 'krs' AND indicator_code = 'sector_total'
                  AND geography_version LIKE 'fixture-sec-%'
                """
            )
        }

    with database_connection(application_name="datlas_sector_test") as connection:
        with connection.transaction(force_rollback=True):
            apply_sector_schema(connection)
            for version, kreise in ((old, ("99001",)), (new, ("99001", "99003"))):
                connection.execute(
                    "INSERT INTO normalized.land VALUES (%s,'99','Fixland',%s,2e6,'f')", (version, square)
                )
                for kreis in kreise:
                    connection.execute(
                        "INSERT INTO normalized.kreis VALUES (%s,%s,'99',%s,'Kreis',NULL,%s,1e6,'f')",
                        (version, kreis, f"Kreis {kreis}", square),
                    )
            copy_rows(connection, schema="raw", table="ba_regionalreport",
                      columns=REGIONALREPORT_COLUMNS,
                      rows=(row for key, path in reports.items()
                            for row in regionalreport_rows(path, key, FILE_DATE)))
            upsert_sector_catalogue(connection)

            # Everything on the old geography first: 99003 is missing from
            # it in 1999, where it has a value -> refused.
            with pytest.raises(psycopg.errors.RaiseException, match="99003 1999-03-31"):
                with connection.transaction():
                    refresh(connection, [old] * 5)

            refresh(connection, versions)
            first = stored(connection)
            # 'x' where the geography has the Kreis: not_reported, own reason.
            connection.execute(
                "INSERT INTO normalized.kreis VALUES (%s,'99003','99','Kreis 99003','Kreis',NULL,%s,1e6,'f')",
                (old, square),
            )
            refresh(connection, versions)
            second = stored(connection)

    q1998, q1999 = date(1998, 3, 31), date(1999, 3, 31)
    assert first[(old, "99001", q1998)] == (100.0, "value", None)
    assert first[(new, "99001", q1999)] == (100.0, "value", None)
    assert first[(new, "99003", q1999)] == (100.0, "value", None)
    assert (old, "99003", q1998) not in first
    # one version per quarter: no copy of 1999 under the old version
    assert not any(version == old and quarter == q1999 for version, _, quarter in first)
    assert not any(version == new and quarter < q1999 for version, _, quarter in first)
    assert second[(old, "99003", q1998)] == (None, "not_reported", "source_not_meaningful")


@pytest.mark.contract
def test_year_on_year_pairs_cross_a_geography_change_only() -> None:
    from src.database.indicators import year_on_year_version_pairs

    versions = {
        date(2025, 3, 31): "vg250-2025-12-31", date(2025, 6, 30): "vg250-2025-12-31",
        date(2025, 12, 31): "vg250-2025-12-31", date(2026, 3, 31): "vg250-2026-01-01",
        date(2026, 6, 30): "vg250-2026-01-01",
    }
    assert year_on_year_version_pairs(versions) == [("vg250-2025-12-31", "vg250-2026-01-01")]
    assert year_on_year_version_pairs({date(2026, 3, 31): "vg250-2026-01-01"}) == []


def _square(x0: int, size: int) -> str:
    x1, y0, y1 = x0 + size, 3_200_000, 3_200_000 + size
    return f"SRID=3035;MULTIPOLYGON((({x0} {y0},{x1} {y0},{x1} {y1},{x0} {y1},{x0} {y0})))"


@pytest.mark.integration
def test_year_on_year_change_is_withheld_where_a_kreis_changed_territory(tmp_path) -> None:
    """ADR 022 WP8 on synthetic data, as Main-Kinzig and Hanau in 2026: the
    newest quarter (fixture year 2099) lies on another version than the
    quarter a year earlier. The official (Destatis) areas decide:
    - 99001: cadastral area +0.3 km² (0.03 %), polygon +1 km² (a VG250
      survey correction): same territory, keeps its previous-year value;
    - 99002: cadastral area +1.01 km²: changed;
    - 99003: new Kreis: changed.
    Changed Kreise get 'territory_changed', no previous-year value, a note."""
    from src.database.connection import database_connection
    from src.database.load import copy_rows
    from src.ingestion.ba_sectors import apply_sector_schema
    from src.database.indicators import sector_row_indicators, upsert_sector_catalogue

    old, new = "fixture-sec-2098", "fixture-sec-2099"
    file_date = date(2099, 3, 31)
    official_from, official_to = date(2098, 12, 31), date(2099, 3, 31)
    labels = ["Mrz. 99", "Dez. 98", "Sep. 98", "Jun. 98", "Mrz. 98"]
    quarters = [date(2098, 3, 31), date(2098, 6, 30), date(2098, 9, 30), date(2098, 12, 31), file_date]
    reports = {
        key: build_regionalreport(tmp_path / f"{key}.xlsx", key, KREIS_A,
                                  berichtsmonat="31. März 2099", labels=labels,
                                  older="x" if key == "99003" else None)
        for key in ("99001", "99002", "99003")
    }
    # squares of about 1,000 km²
    geometries = {
        old: {"99001": _square(4_000_000, 31_623), "99002": _square(4_100_000, 31_623)},
        new: {"99001": _square(4_000_000, 31_639), "99002": _square(4_100_000, 31_623),
              "99003": _square(4_200_000, 10_000)},
    }
    destatis = {
        official_from: {"99001": "1000.00", "99002": "1000.00"},
        official_to: {"99001": "1000.30", "99002": "1001.01", "99003": "100.00"},
    }

    with database_connection(application_name="datlas_sector_test") as connection:
        with connection.transaction(force_rollback=True):
            apply_sector_schema(connection)
            for version, kreise in geometries.items():
                connection.execute(
                    "INSERT INTO normalized.land VALUES (%s,'99','Fixland',%s,2e6,'f')",
                    (version, _square(4_000_000, 300_000)),
                )
                for kreis, geometry in kreise.items():
                    connection.execute(
                        "INSERT INTO normalized.kreis VALUES (%s,%s,'99',%s,'Kreis',NULL,%s,1e6,'f')",
                        (version, kreis, f"Kreis {kreis}", geometry),
                    )
            for day, areas in destatis.items():
                for kreis, area in areas.items():
                    connection.execute(
                        """
                        INSERT INTO raw.destatis_gv (territorial_date, sheet_row, record_type, level,
                            region_key, ags, name, area_km2, population_date, source_path,
                            source_sha256, source_url, publisher, license)
                        VALUES (%s, 1, '60', 'gem', %s, %s, 'Fixgemeinde', %s, %s, 'f', 'f', 'f', 'f', 'f')
                        """,
                        (day, f"{kreis}0000000", f"{kreis}000", area, day),
                    )
            copy_rows(connection, schema="raw", table="ba_regionalreport",
                      columns=REGIONALREPORT_COLUMNS,
                      rows=(row for key, path in reports.items()
                            for row in regionalreport_rows(path, key, file_date)))
            upsert_sector_catalogue(connection)
            connection.execute(
                "SELECT * FROM normalized.refresh_ba_sectors(%s, %s, %s)",
                (quarters, [old] * 4 + [new], sector_row_indicators()),
            ).fetchall()
            changed = [row[0] for row in connection.execute(
                "SELECT kreis_key FROM normalized.refresh_kreis_continuity(%s, %s, %s, %s)",
                (old, new, official_from, official_to),
            )]
            geometry_changed = connection.execute(
                """
                SELECT geometry_changed_m2 FROM normalized.kreis_continuity
                WHERE version_from = %s AND version_to = %s AND kreis_key = '99001'
                """,
                (old, new),
            ).fetchone()[0]
            view = {
                key: (previous, status, note, version)
                for key, previous, status, note, version in connection.execute(
                    """
                    SELECT region_key, metal_electrical_steel_previous_year,
                           metal_electrical_steel_previous_year_status, quality_note, geography_version
                    FROM analytical.current_sectors WHERE level = 'krs'
                    """
                )
            }

    assert changed == ["99002", "99003"]
    assert geometry_changed > 900_000  # the polygon moved; the territory did not
    assert set(view) == {"99001", "99002", "99003"}
    assert view["99001"] == (20.0, "value", None, new)
    for key in ("99002", "99003"):
        previous, status, note, version = view[key]
        assert (previous, status, version) == (None, "territory_changed", new)
        assert "Kreisgebiet" in note
