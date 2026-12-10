"""Source contracts for the Germany layer.

Every number here was observed on the delivered source files on 2026-11-09
(see docs/data-sources.md). A changed checksum or count is a contract
violation, not something to adapt to silently.
"""

from dataclasses import dataclass
from datetime import date
from pathlib import Path


GERMANY_RAW_ROOT = Path("data/raw/germany")


@dataclass(frozen=True)
class Vg250Contract:
    vintage: date
    source_url: str
    archive_path: Path
    archive_size_bytes: int
    archive_sha256: str
    geopackage_member: str
    source_crs_epsg: int
    publisher: str
    license: str
    attribution: str
    # level -> (all delivered features, land features with GF = 4)
    feature_counts: dict[str, tuple[int, int]]

    @property
    def layers(self) -> dict[str, str]:
        return {level: f"vg250_{level}" for level in self.feature_counts}


VG250_PUBLISHER = "Bundesamt für Kartographie und Geodäsie (BKG)"
# Source note prescribed by the BKG terms of use delivered with the 2025 and
# 2026 vintages ("© BKG (Jahr des letzten Datenbezugs) dl-de/by-2-0,
# Datenquellen: ..."), with the change note; data retrieved in 2026.
VG250_ATTRIBUTION_2026 = (
    "© BKG 2026 (Daten verändert), dl-de/by-2-0, Datenquellen: "
    "https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf"
)


def _vg250(
    vintage: date, archive_size_bytes: int, archive_sha256: str,
    geopackage_member: str, attribution: str,
    feature_counts: dict[str, tuple[int, int]],
) -> Vg250Contract:
    """BKG VG250, layers per level (ebenen), UTM32s GeoPackage, of one vintage:
    BKG publishes one per 01.01. and one per 31.12. of every year."""
    stamp = "01-01" if (vintage.month, vintage.day) == (1, 1) else "12-31"
    folder = "vg250_ebenen_0101" if stamp == "01-01" else "vg250_ebenen_1231"
    file_name = f"vg250_{stamp}.utm32s.gpkg.ebenen.zip"
    return Vg250Contract(
        vintage=vintage,
        source_url=(
            f"https://daten.gdz.bkg.bund.de/produkte/vg/{folder}/{vintage.year}/{file_name}"
        ),
        archive_path=GERMANY_RAW_ROOT / "vg250" / vintage.isoformat() / file_name,
        archive_size_bytes=archive_size_bytes,
        archive_sha256=archive_sha256,
        geopackage_member=geopackage_member,
        source_crs_epsg=25832,
        publisher=VG250_PUBLISHER,
        license="dl-de/by-2-0",
        attribution=attribution,
        feature_counts=feature_counts,
    )


VG250_2022_12_31 = _vg250(
    date(2022, 12, 31), 72_214_199,
    "4a4d9590cac21028c3f120172d1ab3b026ac0a8b202d0f168e1304383ae44e59",
    "vg250_12-31.utm32s.gpkg.ebenen/vg250_ebenen_1231/DE_VG250.gpkg",
    "© GeoBasis-DE / BKG 2022 (Daten verändert)",
    {"sta": (11, 1), "lan": (35, 16), "krs": (430, 400), "gem": (11_119, 10_990)},
)
VG250_2025_12_31 = _vg250(
    date(2025, 12, 31), 70_627_276,
    "df71d6a7ec0a0ca38e0559d9a90523a81c7948c74e7c7c3ddeab79041d1046f5",
    "vg250_ebenen_1231/DE_VG250.gpkg",
    VG250_ATTRIBUTION_2026,
    {"sta": (11, 1), "lan": (34, 16), "krs": (433, 400), "gem": (11_103, 10_949)},
)
VG250_2026_01_01 = _vg250(
    date(2026, 1, 1), 70_630_747,
    "6b096eb4862b4eafda9294e425fb5a6d0e7773eb5815a4d4edc78b639ec2728f",
    "vg250_ebenen_0101/DE_VG250.gpkg",
    VG250_ATTRIBUTION_2026,
    {"sta": (11, 1), "lan": (34, 16), "krs": (434, 401), "gem": (11_094, 10_939)},
)


@dataclass(frozen=True)
class GeographyVersion:
    """One normalized geography: a VG250 vintage and the reference dates for
    which it was verified to give the territory (Gebietsstand) of the data.

    A value is stored under the version whose verified range holds its
    reference date (ADR 022). A range is extended only after the Destatis
    Gemeinde list of the new date matches the version (check
    geography_matches_destatis).
    """

    version: str
    vg250: Vg250Contract
    verified_from: date
    verified_to: date
    evidence: str

    def covers(self, reference_date: date) -> bool:
        return self.verified_from <= reference_date <= self.verified_to


class GeographyNotVerified(LookupError):
    """No geography version is verified for a reference date."""


GEOGRAPHY_VERSIONS: tuple[GeographyVersion, ...] = (
    GeographyVersion(
        version="vg250-2022-12-31",
        vg250=VG250_2022_12_31,
        verified_from=date(2022, 5, 15),
        verified_to=date(2022, 5, 15),
        evidence=(
            "Zensus 2022 (Gebietsstand 15.05.2022): all 10,786 Gemeinde keys "
            "match; VG-Hist: no Kreis change between 15.05. and 31.12.2022."
        ),
    ),
    GeographyVersion(
        version="vg250-2025-12-31",
        vg250=VG250_2025_12_31,
        verified_from=date(2025, 1, 1),
        verified_to=date(2025, 12, 31),
        evidence=(
            "VG250 01.01.2025 and 31.12.2025: identical Gemeinde keys and Kreis "
            "areas (Schwaförden/Sudwalde exchange 0.51 km² inside 03251); "
            "Destatis Gemeinde list 31.12.2025: identical keys; BA "
            "Gemeindedaten 30.06.2025: 10,752 of 10,752 keys match."
        ),
    ),
    GeographyVersion(
        version="vg250-2026-01-01",
        vg250=VG250_2026_01_01,
        verified_from=date(2026, 1, 1),
        verified_to=date(2026, 9, 30),
        evidence=(
            "Destatis Gemeinde lists 31.03., 30.06. and 30.09.2026: identical "
            "keys, no Kreis area change above 0.5 km²; 401 Kreise (Hanau "
            "06415 kreisfrei since 01.01.2026)."
        ),
    ),
)

# Zensus 2022 is kept on the geography of its own Gebietsstand: the source
# of checks 1-4 (ADR 017), not shown on the map.
CENSUS_GEOGRAPHY_VERSION = "vg250-2022-12-31"
# The forecast is about today: the newest geography (ADR 022).
FORECAST_GEOGRAPHY_VERSION = "vg250-2026-01-01"


def geography_version(version: str) -> GeographyVersion:
    for candidate in GEOGRAPHY_VERSIONS:
        if candidate.version == version:
            return candidate
    raise KeyError(f"unknown geography version {version!r}")


def geography_for(reference_date: date) -> GeographyVersion:
    """The geography verified for a reference date; refuses unverified dates
    instead of falling back to another territory."""
    matches = [g for g in GEOGRAPHY_VERSIONS if g.covers(reference_date)]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise GeographyNotVerified(
            f"{reference_date}: several geography versions claim it: "
            f"{[g.version for g in matches]}"
        )
    raise GeographyNotVerified(
        f"No geography version is verified for {reference_date}. Load the "
        "Destatis Gemeinde list of that date; if it matches the newest VG250 "
        "version (check geography_matches_destatis), extend that version's "
        "verified range in src/ingestion/contract.py, otherwise add the next "
        "VG250 vintage (docs/runbook.md, 'A new territorial status')."
    )


# ---------------------------------------------------------------------------
# Destatis Gemeindeverzeichnis, quarterly extract: the official list of
# Gemeinden and Kreise on a quarter-end, with cadastral area and population
# (ADR 022). Verifies each geography version and gives the population of the
# forecast geography.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DestatisGvQuarter:
    territorial_date: date
    sha256: str
    size_bytes: int
    # Reference date of the area and population columns (a year-end).
    population_date: date


@dataclass(frozen=True)
class DestatisGvContract:
    title: str
    publisher: str
    terms: str
    attribution: str
    # Destatis keeps only the current file per quarter of the year online
    # (q = 1..4); older quarters exist only as the copies archived here.
    url_template: str
    sheet_prefix: str
    header_fragments: tuple[str, ...]
    first_data_row: int
    # Delivered Gemeinde rows that have no VG250 geometry (shared
    # German-Luxembourg territory, coastal waters): 12-digit ARS -> name.
    keys_without_geometry: dict[str, str]
    # Plausibility floor: a file with fewer units is truncated or a different product.
    min_kreise: int
    min_gemeinden: int
    # Kreis area may change by at most this many km² between two quarters of
    # one geography version (cadastral corrections); more means the Kreis
    # territory changed.
    max_kreis_area_change_km2: float
    quarters: tuple[DestatisGvQuarter, ...]

    def url(self, territorial_date: date) -> str:
        return self.url_template.format(quarter=(territorial_date.month - 1) // 3 + 1)

    def path(self, territorial_date: date) -> Path:
        return (
            GERMANY_RAW_ROOT / "destatis_gv" / territorial_date.isoformat()
            / f"gv-{territorial_date.isoformat()}.xlsx"
        )

    def quarter(self, territorial_date: date) -> DestatisGvQuarter | None:
        for quarter in self.quarters:
            if quarter.territorial_date == territorial_date:
                return quarter
        return None


DESTATIS_GV_CONTRACT = DestatisGvContract(
    title=(
        "Gemeindeverzeichnis: Alle politisch selbständigen Gemeinden mit "
        "ausgewählten Merkmalen (Quartalsausgabe)"
    ),
    publisher="Statistisches Bundesamt (Destatis)",
    terms=(
        "© Statistisches Bundesamt (Destatis); Vervielfältigung und Verbreitung, "
        "auch auszugsweise, mit Quellenangabe gestattet."
    ),
    attribution=(
        "Gemeindeverzeichnis-Informationssystem GV-ISys, © Statistisches "
        "Bundesamt (Destatis), 2026"
    ),
    url_template=(
        "https://www.destatis.de/DE/Themen/Laender-Regionen/Regionales/"
        "Gemeindeverzeichnis/Administrativ/Archiv/GVAuszugQ/"
        "AuszugGV{quarter}QAktuell.xlsx?__blob=publicationFile"
    ),
    sheet_prefix="Onlineprodukt_Gemeinden",
    header_fragments=(
        "Satzart", "Textkennzeichen", "Amtlicher Regionalschlüssel (ARS)",
        "Gemeindename", "Fläche km2", "Bevölkerung auf Grundlage des Zensus 2022",
    ),
    first_data_row=7,
    keys_without_geometry={
        "070009999999": "Gemeinsames deutsch-luxemburgisches Hoheitsgebiet",
        "100429999999": "Deutsch-luxemburgisches Hoheitsgebiet",
        "130009999998": "gemeindefreies Gebiet M-V",
        "130009999999": "Küstengewässer einschl. Anteil am Festlandsockel",
    },
    min_kreise=400,
    min_gemeinden=10_000,
    max_kreis_area_change_km2=0.5,
    quarters=(
        DestatisGvQuarter(
            date(2025, 12, 31),
            "9409b968fdfc58c6e57237db556b48ccd31c845308ba046e0471e3fde149935e",
            1_871_216, date(2024, 12, 31),
        ),
        DestatisGvQuarter(
            date(2026, 3, 31),
            "f927c3085f81ce3a6e395291f669b3e7836de8055483b7db737789b48f268fa5",
            1_869_325, date(2024, 12, 31),
        ),
        DestatisGvQuarter(
            date(2026, 6, 30),
            "92e51ee097b1fea2f76a1c383c02d01ffa889975647d640b61c39845a1067174",
            1_868_818, date(2024, 12, 31),
        ),
        DestatisGvQuarter(
            date(2026, 9, 30),
            "45e979afe2e4354758e52f7b5b0c2a8167dd9db4a13585cec6acf17211f3b5f3",
            1_872_608, date(2025, 12, 31),
        ),
    ),
)


@dataclass(frozen=True)
class ZensusExtract:
    regional_variable: str
    level: str
    region_count: int
    csv_sha256: str

    def csv_path(self, table_code: str) -> Path:
        return (
            GERMANY_RAW_ROOT
            / "zensus2022"
            / table_code
            / f"{table_code}_{self.regional_variable}_flat.csv"
        )


@dataclass(frozen=True)
class ZensusContract:
    api_root: str
    table_code: str
    statistic_code: str
    reference_date: date
    territorial_status: date
    age_variable: str
    # The measure served by the Germany layer is total population: the row
    # of each region without an age class (empty 2_variable_attribute_code).
    # Destatis publishes official population counts unperturbed; the age
    # classes are perturbed by the Cell Key Method and stay raw-only.
    age_class_codes: tuple[str, ...]
    publisher: str
    license: str
    attribution: str
    token_environment_variable: str
    extracts: tuple[ZensusExtract, ...]

    @property
    def tablefile_url(self) -> str:
        return f"{self.api_root}/data/tablefile"


@dataclass(frozen=True)
class BaVintage:
    """What is known about one published vintage of the BA Gemeindedaten.

    A vintage listed here is verified against its checksum and counts. A
    newer vintage (published yearly) is accepted when it passes the
    structural contract; its counts and key exceptions are then reported by
    the checks for review instead of being compared with pinned values.
    """

    reference_date: date
    sha256: str
    size_bytes: int
    # rows of the sheet "Gemeindedaten" per key length
    gemeinde_rows: int
    kreis_rows: int
    regierungsbezirk_rows: int
    # BA keys (territorial status of the reference date) without a VG250 match
    gemeinden_without_geography: frozenset[str]
    # incorporated VG250 Gemeinden absent from the BA file (merged after 2022)
    geography_without_source: frozenset[str]


@dataclass(frozen=True)
class BaGemeindedatenContract:
    source_code: str
    title: str
    publisher: str
    product_id: int
    url_template: str
    homepage: str
    citation: str
    terms: str
    # Sheet names, in order of use, and the delivered column layout.
    data_sheet: str
    laender_sheet: str
    imprint_sheet: str
    first_data_row: int
    column_numbers: tuple[int, ...]
    # Text of the column-number row (row 8) is 1..13; the header cells below
    # are matched after collapsing whitespace.
    header_fragments: tuple[str, ...]
    unassigned_label: str
    germany_label: str
    land_count: int
    suppressed_sign: str
    vintages: tuple[BaVintage, ...]

    def url(self, reference_date: date) -> str:
        return self.url_template.format(yyyymm=reference_date.strftime("%Y%m"))

    def path(self, reference_date: date) -> Path:
        stamp = reference_date.strftime("%Y%m")
        return (
            GERMANY_RAW_ROOT
            / "ba_gemeindedaten"
            / reference_date.isoformat()
            / f"gemband-dlk-0-{stamp}.xlsx"
        )

    def vintage(self, reference_date: date) -> BaVintage | None:
        for vintage in self.vintages:
            if vintage.reference_date == reference_date:
                return vintage
        return None

    @property
    def latest_known(self) -> date:
        return max(vintage.reference_date for vintage in self.vintages)


# Indicator code, German source label, column number in the BA table.
# Codes are theme-independent keys of normalized.indicator.
BA_INDICATORS: tuple[tuple[str, str, int], ...] = (
    ("employees_residence", "Sozialversicherungspflichtig Beschäftigte am Wohnort", 1),
    ("employees_residence_men", "darunter Männer (Wohnort)", 2),
    ("employees_residence_women", "darunter Frauen (Wohnort)", 3),
    ("employees_residence_german", "darunter Deutsche (Wohnort)", 4),
    ("employees_residence_foreign", "darunter Ausländer (Wohnort)", 5),
    ("employees_residence_under_20", "darunter unter 20 Jahre (Wohnort)", 6),
    ("employees_residence_20_to_24", "darunter 20 bis unter 25 Jahre (Wohnort)", 7),
    ("employees_residence_55_and_over", "darunter 55 Jahre und älter (Wohnort)", 8),
    ("employees_workplace", "Sozialversicherungspflichtig Beschäftigte am Arbeitsort", 9),
    ("employees_residence_equals_workplace", "Wohnort gleich Arbeitsort", 10),
    ("commuters_in", "Einpendler", 11),
    ("commuters_out", "Auspendler", 12),
    ("establishments", "Zahl der Betriebe", 13),
)

# Measures whose Gemeinde values add up to the Kreis and Land values. The
# commuter columns and "Wohnort gleich Arbeitsort" depend on the level (a
# commuter between two Gemeinden of one Kreis is not a Kreis commuter).
BA_ADDITIVE_INDICATORS: frozenset[str] = frozenset(
    {
        "employees_residence",
        "employees_residence_men",
        "employees_residence_women",
        "employees_residence_german",
        "employees_residence_foreign",
        "employees_residence_under_20",
        "employees_residence_20_to_24",
        "employees_residence_55_and_over",
        "employees_workplace",
        "establishments",
    }
)

BA_GEMEINDEDATEN_CONTRACT = BaGemeindedatenContract(
    source_code="ba_gemeindedaten",
    title=(
        "Gemeindedaten der sozialversicherungspflichtig Beschäftigten nach "
        "Wohn- und Arbeitsort"
    ),
    publisher="Statistik der Bundesagentur für Arbeit",
    product_id=229,
    url_template=(
        "https://statistik.arbeitsagentur.de/Statistikdaten/Detail/{yyyymm}/"
        "iiia6/beschaeftigung-sozbe-gemband/gemband-dlk-0-{yyyymm}-xlsx.xlsx"
        "?__blob=publicationFile&v=1"
    ),
    homepage="https://statistik.arbeitsagentur.de/",
    citation=(
        "Statistik der Bundesagentur für Arbeit, Tabellen, Gemeindedaten der "
        "sozialversicherungspflichtig Beschäftigten nach Wohn- und Arbeitsort, "
        "Nürnberg"
    ),
    terms=(
        "© Statistik der Bundesagentur für Arbeit. Free use with source "
        "citation; contents must not be altered; own calculations must be "
        "marked; online publications should link to the BA statistics homepage."
    ),
    data_sheet="Gemeindedaten",
    laender_sheet="Länder",
    imprint_sheet="Impressum",
    first_data_row=10,
    column_numbers=tuple(range(1, 14)),
    header_fragments=(
        "Sozialversicherungspflichtig Beschäftigte am",
        "Wohnort",
        "Arbeitsort",
        "Zahl der Betriebe",
    ),
    unassigned_label="keine Angabe/keine Zuordnung möglich",
    germany_label="Deutschland",
    land_count=16,
    suppressed_sign="*",
    vintages=(
        BaVintage(
            reference_date=date(2025, 6, 30),
            sha256="a89513bdd5bfa967f9b81b86910e2e5d04376f82ef56b4e86f2212922a5953ff",
            size_bytes=1_608_751,
            gemeinde_rows=10_752,
            kreis_rows=294,
            regierungsbezirk_rows=20,
            gemeinden_without_geography=frozenset(
                {"07232503", "14522275", "16061119", "16076094"}
            ),
            geography_without_source=frozenset(
                {
                    "01059101", "01059141", "06635005", "07232004", "07232089",
                    "07232096", "13071017", "13071114", "14522450", "14522620",
                    "16061007", "16061028", "16061039", "16061049", "16061065",
                    "16061067", "16061068", "16061077", "16061084", "16061091",
                    "16061096", "16061097", "16061111", "16063028", "16063037",
                    "16064014", "16064055", "16064058", "16064072", "16064073",
                    "16066073", "16067036", "16068043", "16071077", "16076004",
                    "16076026", "16076038", "16076084",
                }
            ),
        ),
    ),
)


# ---------------------------------------------------------------------------
# Sector data (third theme, ADR 020): BA Regionalreport per Kreis and BA
# Beschäftigte nach Wirtschaftszweigen per Land. Both quarterly, employees
# subject to social insurance at place of work.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BaRegionalreportContract:
    source_code: str
    title: str
    product_id: int
    url_template: str
    citation: str
    # Table 2.3, column 1 after whitespace collapse, in delivered order, with
    # the indicator code each row feeds (None: kept in raw, used by checks).
    sector_rows: tuple[tuple[str, str | None, str], ...]
    quarters_per_file: int
    # Kreis keys are those of the hierarchy (400 for VG250 2022).
    probe_kreis_key: str

    def url(self, kreis_key: str, file_date: date) -> str:
        return self.url_template.format(kreis=kreis_key, yyyymm=file_date.strftime("%Y%m"))

    def path(self, kreis_key: str, file_date: date) -> Path:
        stamp = file_date.strftime("%Y%m")
        return (
            GERMANY_RAW_ROOT / "ba_regionalreport" / file_date.isoformat()
            / f"bst-reg-{kreis_key}-0-{stamp}.xlsx"
        )


@dataclass(frozen=True)
class BaWzHeftContract:
    source_code: str
    title: str
    url_template: str
    citation: str
    sheet: str
    # File region code ('01'..'16', 'd') -> region key in the hierarchy.
    regions: dict[str, str]
    value_columns: int

    def url(self, region_code: str, file_date: date) -> str:
        return self.url_template.format(ll=region_code, yyyymm=file_date.strftime("%Y%m"))

    def path(self, region_code: str, file_date: date) -> Path:
        stamp = file_date.strftime("%Y%m")
        return (
            GERMANY_RAW_ROOT / "ba_wz_heft" / file_date.isoformat()
            / f"wz-heft-{region_code}-0-{stamp}.xlsx"
        )


BA_REGIONALREPORT_CONTRACT = BaRegionalreportContract(
    source_code="ba_regionalreport",
    title="Regionalreport über Beschäftigte (Quartalszahlen)",
    product_id=709,
    url_template=(
        "https://statistik.arbeitsagentur.de/Statistikdaten/Detail/{yyyymm}/"
        "iiia6/beschaeftigung-reg-bst-reg/bst-reg-{kreis}-0-{yyyymm}-xlsx.xlsx"
        "?__blob=publicationFile&v=1"
    ),
    citation=(
        "Statistik der Bundesagentur für Arbeit, Tabellen, Regionalreport über "
        "Beschäftigte (Quartalszahlen)"
    ),
    sector_rows=(
        ("Insgesamt", "sector_total", "Insgesamt"),
        ("A", "sector_a", "Land-, Forstwirtschaft und Fischerei"),
        ("B,D,E", "sector_b_d_e", "Bergbau, Energie- und Wasserversorgung, Entsorgungswirtschaft"),
        ("C", "sector_c", "Verarbeitendes Gewerbe"),
        ("dav. 10-15, 18, 21, 31", "sector_c_consumer_goods",
         "Herstellung von überwiegend häuslich konsumierten Gütern (ohne Güter der Metall-, Elektro- und Chemieindustrie)"),
        ("24-30, 32, 33", "sector_c_metal_electrical_steel",
         "Metall- und Elektroindustrie sowie Stahlindustrie"),
        ("16, 17, 19, 20, 22, 23", "sector_c_intermediate_goods",
         "Herstellung von Vorleistungsgütern, insbesondere von chemischen Erzeugnissen und Kunststoffwaren (ohne Güter der Metall- und Elektroindustrie)"),
        ("F", "sector_f", "Baugewerbe"),
        ("G", "sector_g", "Handel, Instandhaltung, Reparatur von Kfz"),
        ("H", "sector_h", "Verkehr und Lagerei"),
        ("I", "sector_i", "Gastgewerbe"),
        ("J", "sector_j", "Information und Kommunikation"),
        ("K", "sector_k", "Erbringung von Finanz- und Versicherungsdienstleistungen"),
        ("L,M", "sector_l_m", "Immobilien, freiberufliche wissenschaftliche und technische Dienstleistungen"),
        ("N", "sector_n", "sonstige wirtschaftliche Dienstleistungen"),
        ("dav. N (ohne ANÜ)", "sector_n_excl_temporary_agency",
         "sonstige wirtschaftliche Dienstleistungen (ohne Arbeitnehmerüberlassung)"),
        ("782.783", "sector_temporary_agency", "Arbeitnehmerüberlassung"),
        ("O, U", "sector_o_u", "Öffentliche Verwaltung, Verteidigung, Sozialversicherung, Exterritoriale Organisationen"),
        ("P", "sector_p", "Erziehung und Unterricht"),
        ("86", "sector_q86", "Gesundheitswesen"),
        ("87.88", "sector_q87_88", "Heime und Sozialwesen"),
        ("R,S,T", "sector_r_s_t", "sonstige Dienstleistungen, Private Haushalte"),
        ("", "sector_unassigned", "keine Zuordnung möglich"),
        ("A", None, "Land-, Forstwirtschaft und Fischerei (Sektoren)"),
        ("B - F", None, "Produzierendes Gewerbe"),
        ("G - U", None, "Dienstleistungsbereich"),
    ),
    quarters_per_file=5,
    probe_kreis_key="01001",
)

BA_WZ_HEFT_CONTRACT = BaWzHeftContract(
    source_code="ba_wz_heft",
    title="Beschäftigte nach Wirtschaftszweigen (WZ 2008) (Quartalszahlen)",
    url_template=(
        "https://statistik.arbeitsagentur.de/Statistikdaten/Detail/{yyyymm}/"
        "iiia6/beschaeftigung-sozbe-wz-heft/wz-heft-{ll}-0-{yyyymm}-xlsx.xlsx"
        "?__blob=publicationFile&v=1"
    ),
    citation=(
        "Statistik der Bundesagentur für Arbeit, Tabellen, Beschäftigte nach "
        "Wirtschaftszweigen (WZ 2008) (Quartalszahlen)"
    ),
    sheet="SVB - Tabelle I",
    regions={**{f"{n:02d}": f"{n:02d}" for n in range(1, 17)}, "d": "DG"},
    value_columns=11,
)

# Newest quarter loaded when no file date is configured (both products were
# online for it on 14 Nov 2026; the next, 30 Jun 2026, is due in January 2027).
SECTOR_LATEST_KNOWN = date(2026, 3, 31)

@dataclass(frozen=True)
class SectorSourceDiscrepancy:
    """A reviewed gap between a Land's published figure and the sum of the
    Kreise datlas loads for it, with its cause documented. The check accepts
    exactly this gap for this Land and quarter; the map shows the note for
    the Kreis and the Land."""

    quarter: date
    land_key: str
    kreis_key: str
    kreise_below_land: int
    note_de: str


# Observed on 14 Nov 2026 in the files for 31 Mar 2026: Main-Kinzig-Kreis
# falls from 142,459 to 93,730 employees (-34 %), and the Kreise of Hessen fall
# 47,649 short of the Land. First taken for an error in the BA's figures; the
# cause (found 29 Nov 2026) is a boundary change: Hanau left the Kreis on
# 1 Jan 2026 as kreisfreie Stadt 06415 (Gemeinde 06435014 -> 06415000;
# Destatis Gebietsänderungen 2026, 06/2026/0013-R). The BA reports each quarter
# on the territory of its reporting date and now has 401 Kreise; datlas loads
# only the 400 Kreise of its 2022 geography, so Hanau's file (bst-reg-06415, 47,649
# employees, equal to the gap in every section) is never downloaded.
# The BA's figures are complete. The entry covers 31 Mar 2026 only: from the
# 30 Jun 2026 file (due January 2027) the same gap fails check 14 until the
# geography is updated or Hanau is mapped to its old Kreis.
SECTOR_SOURCE_DISCREPANCIES: tuple[SectorSourceDiscrepancy, ...] = (
    SectorSourceDiscrepancy(
        quarter=date(2026, 3, 31),
        land_key="06",
        kreis_key="06435",
        kreise_below_land=47_649,
        note_de=(
            "Hanau ist seit dem 1. Januar 2026 kreisfrei und gehört nicht mehr zum "
            "Main-Kinzig-Kreis. Die BA weist den Kreis zum 31. März 2026 ohne Hanau "
            "aus, die Karte zeigt aber noch die Kreisgrenzen vom 31.12.2022 mit Hanau. "
            "Die 47.649 Beschäftigten in Hanau sind deshalb im Wert für Hessen "
            "enthalten, aber in keinem Kreis der Karte. Die Zahlen der BA sind "
            "vollständig."
        ),
    ),
)
# Germany includes employees who cannot be assigned to a Land (Gemeindedaten:
# 2,160 on 30 Jun 2025); the gap may not exceed this share of Germany.
MAX_UNASSIGNED_SHARE = 1e-4

# Manufacturing groups of the Regionalreport as WZ 2008 divisions, so the
# Land values from the WZ booklets can be grouped the same way.
SECTOR_GROUP_DIVISIONS: dict[str, tuple[str, ...]] = {
    "sector_c_consumer_goods": ("10", "11", "12", "13", "14", "15", "18", "21", "31"),
    "sector_c_metal_electrical_steel": ("24", "25", "26", "27", "28", "29", "30", "32", "33"),
    "sector_c_intermediate_goods": ("16", "17", "19", "20", "22", "23"),
}
# The four industries of the Avenir question, published only per Land.
LAND_DIVISIONS: dict[str, tuple[str, str]] = {
    "29": ("wz_29", "Herstellung von Kraftwagen und Kraftwagenteilen"),
    "28": ("wz_28", "Maschinenbau"),
    "20": ("wz_20", "Herstellung von chemischen Erzeugnissen"),
    "241": ("wz_241", "Erzeugung von Roheisen, Stahl und Ferrolegierungen"),
}


ZENSUS_CONTRACT = ZensusContract(
    api_root="https://ergebnisse.zensus2022.de/api/rest/2020",
    table_code="1000A-1003",
    statistic_code="1000A",
    reference_date=date(2022, 5, 15),
    territorial_status=date(2022, 5, 15),
    age_variable="ALTKL1",
    age_class_codes=(
        "ALT000B017",
        "ALT018B029",
        "ALT030B049",
        "ALT050B064",
        "ALT065BXXX",
    ),
    publisher="Statistische Ämter des Bundes und der Länder",
    license="dl-de/by-2-0",
    attribution=(
        "© Statistische Ämter des Bundes und der Länder, Deutschland, "
        "2026. Lizenziert unter der Datenlizenz Deutschland - "
        "Namensnennung - Version 2.0"
    ),
    token_environment_variable="ZENSUS2022_TOKEN",
    extracts=(
        ZensusExtract(
            regional_variable="GEOBL1",
            level="lan",
            region_count=16,
            csv_sha256=(
                "83b6ea9532e74e4c27327e9d6544e4ab"
                "d48923dc1ae11563225d6acd312674f3"
            ),
        ),
        ZensusExtract(
            regional_variable="GEOLK4",
            level="krs",
            region_count=400,
            csv_sha256=(
                "71946b5fcc69a3e29d5732e33231badd"
                "7a19a7922e7d9bc39efb82d2e868f35f"
            ),
        ),
        ZensusExtract(
            regional_variable="GEOGM4",
            level="gem",
            region_count=10_786,
            csv_sha256=(
                "e3489be7b6c1d432f155788f9c64ea84"
                "e3f94e535891fa2582bbd81c5c681d4a"
            ),
        ),
    ),
)
