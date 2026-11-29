"""Alternative estimates for Kreis values that the BA suppresses ("*") in table
2.3 of the Regionalreport über Beschäftigte. Analysis only: the results are
own calculations ("eigene Berechnungen"), not loaded and not shown on the map.

Two kinds of information, both from published BA tables of the same quarter:

(a) one level up: the Land value of a row (from the divisions in the Land's
    WZ booklet) minus the Land's published Kreise leaves the sum of its
    suppressed Kreise;
(b) broader groupings in the Kreis's own table: total = A + B–F + G–U +
    unassigned, B–F = B,D,E + C + F, C = its three manufacturing groups, and
    so on. A suppressed row is bounded by its published siblings.

Every cell is an integer interval [lo, hi]: published cells are points,
suppressed cells start at [0, ∞). Each identity "aggregate = sum of parts"
narrows the intervals until nothing changes. A value is exact when its interval
is a point. Each identity is first checked on cells that are all published; a
Land and quarter where Σ Kreise ≠ Land on such a row (for example because a
Kreis is missing after a boundary change) is reported and not used.

Usage:
    uv run python -m src.analysis.suppressed_kreise 03103 09161 09262 \
        --wz-dir data/raw/germany/ba_wz_heft --wz-dir <dir with more quarters>
"""

import argparse
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from src.ingestion.ba_sectors import read_regionalreport, read_wz_heft
from src.ingestion.contract import BA_REGIONALREPORT_CONTRACT, GERMANY_RAW_ROOT


INF = math.inf
MES = "sector_c_metal_electrical_steel"
SEKTOR_ROWS = {"A": "sektor_a", "B - F": "sektor_b_f", "G - U": "sektor_g_u"}
# Row names in delivered order: the contract's indicator codes, and names for
# the three sector rows at the bottom of table 2.3 that have no indicator.
ROW_NAMES = tuple(
    indicator if indicator else SEKTOR_ROWS[code]
    for code, indicator, _ in BA_REGIONALREPORT_CONTRACT.sector_rows
)
ROW_LABELS = {
    (indicator if indicator else SEKTOR_ROWS[code]): label
    for code, indicator, label in BA_REGIONALREPORT_CONTRACT.sector_rows
}
# Sums within table 2.3 (checked on fully published Kreise before use).
TABLE_IDENTITIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("sector_total", ("sektor_a", "sektor_b_f", "sektor_g_u", "sector_unassigned")),
    ("sektor_a", ("sector_a",)),
    ("sektor_b_f", ("sector_b_d_e", "sector_c", "sector_f")),
    ("sector_c", ("sector_c_consumer_goods", MES, "sector_c_intermediate_goods")),
    ("sektor_g_u", (
        "sector_g", "sector_h", "sector_i", "sector_j", "sector_k", "sector_l_m",
        "sector_n", "sector_o_u", "sector_p", "sector_q86", "sector_q87_88", "sector_r_s_t",
    )),
    ("sector_n", ("sector_n_excl_temporary_agency", "sector_temporary_agency")),
)


def _span(first: int, last: int) -> tuple[str, ...]:
    return tuple(f"{n:02d}" for n in range(first, last + 1))


# WZ 2008 divisions (groups for temporary agency work) behind each row, as in
# the Land booklets. "XX" is the booklet's "Keine Angabe".
ROW_DIVISIONS: dict[str, tuple[str, ...]] = {
    "sector_a": _span(1, 3),
    "sector_b_d_e": _span(5, 9) + _span(35, 39),
    "sector_c": _span(10, 33),
    "sector_c_consumer_goods": _span(10, 15) + ("18", "21", "31"),
    MES: _span(24, 30) + ("32", "33"),
    "sector_c_intermediate_goods": ("16", "17", "19", "20", "22", "23"),
    "sector_f": _span(41, 43),
    "sector_g": _span(45, 47),
    "sector_h": _span(49, 53),
    "sector_i": _span(55, 56),
    "sector_j": _span(58, 63),
    "sector_k": _span(64, 66),
    "sector_l_m": _span(68, 75),
    "sector_n": _span(77, 82),
    "sector_temporary_agency": ("782", "783"),
    "sector_o_u": ("84", "99"),
    "sector_p": ("85",),
    "sector_q86": ("86",),
    "sector_q87_88": ("87", "88"),
    "sector_r_s_t": _span(90, 98),
    "sector_unassigned": ("XX",),
}

Cell = tuple[str, str, str, date]  # (level K/L/D, region or Land, row or WZ code, quarter)
Constraint = tuple[Cell, tuple[Cell, ...], str]  # aggregate, parts, kind


class Contradiction(ValueError):
    """The published values cannot satisfy an identity."""


@dataclass
class Model:
    values: dict[Cell, list[float]] = field(default_factory=dict)
    constraints: list[Constraint] = field(default_factory=list)
    kreis_names: dict[str, str] = field(default_factory=dict)
    land_quarters: set[tuple[str, date]] = field(default_factory=set)

    def set_published(self, cell: Cell, text: str) -> None:
        self.values[cell] = [0, INF] if text == "*" else [int(text), int(text)]

    def ensure(self, cell: Cell) -> None:
        self.values.setdefault(cell, [0, INF])


def load_model(
    kreis_keys: list[str],
    file_date: date,
    wz_dirs: list[Path],
    regionalreport_dir: Path | None = None,
) -> Model:
    """All Kreise of the targets' Länder and the booklets of those Länder for
    every quarter found in the WZ directories."""
    rr_dir = regionalreport_dir or GERMANY_RAW_ROOT / "ba_regionalreport" / file_date.isoformat()
    lands = sorted({key[:2] for key in kreis_keys})
    model = Model()
    stamp = file_date.strftime("%Y%m")
    for land in lands:
        for path in sorted(rr_dir.glob(f"bst-reg-{land}???-0-{stamp}.xlsx")):
            kreis = path.name.split("-")[2]
            rows = [r for r in read_regionalreport(path, kreis, file_date) if r.table_name == "2.3"]
            order = list(dict.fromkeys(r.sheet_row for r in rows))
            names = dict(zip(order, ROW_NAMES))
            model.kreis_names[kreis] = rows[0].region_label
            for r in rows:
                model.set_published(("K", kreis, names[r.sheet_row], r.quarter_date), r.value)
    quarters = sorted({cell[3] for cell in model.values})
    kreise_by_land = defaultdict(list)
    for kreis in model.kreis_names:
        kreise_by_land[kreis[:2]].append(kreis)

    for quarter in quarters:
        for kreis in model.kreis_names:
            for aggregate, parts in TABLE_IDENTITIES:
                model.constraints.append((
                    ("K", kreis, aggregate, quarter),
                    tuple(("K", kreis, p, quarter) for p in parts),
                    "table",
                ))
        for land in lands:
            booklet = _find_booklet(wz_dirs, land, quarter)
            if booklet is None:
                continue
            model.land_quarters.add((land, quarter))
            for row in booklet.rows:
                model.set_published(("D", land, row.wz_code, quarter), row.values[0])
            divisions = [r.wz_code for r in booklet.rows if len(r.wz_code) == 2]
            model.constraints.append((
                ("D", land, "total", quarter),
                tuple(("D", land, code, quarter) for code in divisions),
                "booklet",
            ))
            model.constraints.append((
                ("L", land, "sector_total", quarter), (("D", land, "total", quarter),), "booklet",
            ))
            for row_name, codes in ROW_DIVISIONS.items():
                parts = tuple(("D", land, code, quarter) for code in codes)
                for part in parts:
                    model.ensure(part)
                model.constraints.append((("L", land, row_name, quarter), parts, "booklet"))
            for aggregate, parts in TABLE_IDENTITIES:
                model.constraints.append((
                    ("L", land, aggregate, quarter),
                    tuple(("L", land, p, quarter) for p in parts),
                    "land_table",
                ))
            for row_name in ROW_NAMES:
                model.constraints.append((
                    ("L", land, row_name, quarter),
                    tuple(("K", kreis, row_name, quarter) for kreis in kreise_by_land[land]),
                    "kreise_to_land",
                ))
    for aggregate, parts, _ in model.constraints:
        for cell in (aggregate, *parts):
            model.ensure(cell)
    return model


def _find_booklet(wz_dirs: list[Path], land: str, quarter: date):
    name = f"wz-heft-{land}-0-{quarter:%Y%m}.xlsx"
    for directory in wz_dirs:
        path = directory / quarter.isoformat() / name
        if path.exists():
            return read_wz_heft(path, quarter)
    return None


def _is_point(interval: list[float]) -> bool:
    return interval[0] == interval[1]


def check_identities(model: Model) -> tuple[dict[str, int], list[str]]:
    """Identities whose cells are all published must hold exactly; Land rows
    count as published where the booklet's divisions alone give a point.
    Returns counts per kind and the failures; a failing Σ Kreise = Land
    removes that Land and quarter from the model."""
    values = solve(model, {"booklet"})
    counts: dict[str, int] = defaultdict(int)
    failures, excluded = [], set()
    for aggregate, parts, kind in model.constraints:
        cells = (aggregate, *parts)
        if kind in ("table", "kreise_to_land") and all(_is_point(values[c]) for c in cells):
            total = sum(values[p][0] for p in parts)
            if total == values[aggregate][0]:
                counts[kind] += 1
            else:
                failures.append(
                    f"{kind} {aggregate[1]} {aggregate[2]} {aggregate[3]}: "
                    f"{values[aggregate][0]:,.0f} ≠ Σ {total:,.0f}"
                )
                if kind == "kreise_to_land":
                    excluded.add((aggregate[1], aggregate[3]))
    if excluded:
        model.constraints = [
            c for c in model.constraints
            if not (c[0][0] in ("L", "D") and (c[0][1], c[0][3]) in excluded)
        ]
        model.land_quarters -= excluded
    return dict(counts), failures


def _narrow(values: dict[Cell, list[float]], cell: Cell, lo: float, hi: float) -> bool:
    current = values[cell]
    new_lo = max(current[0], math.ceil(lo) if lo != -INF else lo)
    new_hi = min(current[1], math.floor(hi) if hi != INF else hi)
    if new_lo > new_hi:
        raise Contradiction(f"{cell}: [{new_lo}, {new_hi}]")
    if (new_lo, new_hi) != (current[0], current[1]):
        values[cell] = [new_lo, new_hi]
        return True
    return False


def propagate(values: dict[Cell, list[float]], constraints: list[Constraint], max_rounds: int = 500) -> None:
    """Narrow every interval with every identity until nothing changes."""
    for _ in range(max_rounds):
        changed = False
        for aggregate, parts, _ in constraints:
            lows = [values[p][0] for p in parts]
            highs = [values[p][1] for p in parts]
            low_sum = sum(lows)
            finite_high = sum(h for h in highs if h != INF)
            open_parts = sum(1 for h in highs if h == INF)
            changed |= _narrow(values, aggregate, low_sum, INF if open_parts else finite_high)
            agg_lo, agg_hi = values[aggregate]
            for index, part in enumerate(parts):
                others_low = low_sum - lows[index]
                if highs[index] == INF:
                    others_high = INF if open_parts > 1 else finite_high
                else:
                    others_high = INF if open_parts else finite_high - highs[index]
                changed |= _narrow(values, part, agg_lo - others_high, agg_hi - others_low)
        if not changed:
            return
    raise RuntimeError("no fixed point")


def solve(model: Model, kinds: set[str]) -> dict[Cell, list[float]]:
    values = {cell: list(interval) for cell, interval in model.values.items()}
    propagate(values, [c for c in model.constraints if c[2] in kinds])
    return values


SCENARIOS = {
    "b": {"table"},
    "a": {"booklet", "land_table", "kreise_to_land"},
    "a+b": {"table", "booklet", "land_table", "kreise_to_land"},
}


def fmt(interval: list[float]) -> str:
    lo, hi = interval
    if lo == hi:
        return f"{lo:,.0f}"
    if hi == INF:
        return f"≥ {lo:,.0f}" if lo else "unbounded"
    return f"{lo:,.0f} – {hi:,.0f}"


def naive_share(model: Model, values: dict[Cell, list[float]], kreis: str, row: str, quarter: date) -> str:
    """Land share of the row times the Kreis total: the estimate that ignores
    which employers are where (for contrast only)."""
    land = kreis[:2]
    row_value = values.get(("L", land, row, quarter))
    total = values.get(("L", land, "sector_total", quarter))
    kreis_total = model.values[("K", kreis, "sector_total", quarter)]
    if not row_value or not total or not all(_is_point(v) for v in (row_value, total, kreis_total)):
        return "–"
    return f"{row_value[0] / total[0] * kreis_total[0]:,.0f}"


def report(model: Model, kreis_keys: list[str], row: str) -> str:
    counts, failures = check_identities(model)
    solved = {name: solve(model, kinds) for name, kinds in SCENARIOS.items()}
    quarters = sorted({cell[3] for cell in model.values if cell[0] == "K"}, reverse=True)
    lines = [
        f"Identities checked on fully published cells: {dict(sorted(counts.items()))}",
        f"Failures (Land and quarter then not used): {failures or 'none'}",
        f"Land booklets used: {sorted((l, q.isoformat()) for l, q in model.land_quarters)}",
        "",
    ]
    for kreis in kreis_keys:
        lines += [
            f"## {model.kreis_names[kreis]}: {ROW_LABELS[row]}",
            "",
            "| Quarter | Published | (b) own table | (a) Land residual | (a)+(b) | Land share × Kreis total |",
            "|---|---|---|---|---|---|",
        ]
        for quarter in quarters:
            cell = ("K", kreis, row, quarter)
            published = model.values[cell]
            lines.append(
                f"| {quarter} | {fmt(published) if _is_point(published) else '*'} | "
                f"{fmt(solved['b'][cell])} | {fmt(solved['a'][cell])} | {fmt(solved['a+b'][cell])} | "
                f"{naive_share(model, solved['a+b'], kreis, row, quarter)} |"
            )
        hidden = [
            name for name in ROW_NAMES
            if any(not _is_point(model.values[("K", kreis, name, q)]) for q in quarters)
        ]
        lines += ["", "Other suppressed cells of this Kreis, (a)+(b):", ""]
        lines.append("| Row | " + " | ".join(str(q) for q in quarters) + " |")
        lines.append("|---|" + "---|" * len(quarters))
        for name in hidden:
            cells = [
                fmt(solved["a+b"][("K", kreis, name, q)])
                if not _is_point(model.values[("K", kreis, name, q)]) else "(published)"
                for q in quarters
            ]
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("kreis_keys", nargs="+")
    parser.add_argument("--file-date", type=date.fromisoformat, default=date(2026, 3, 31))
    parser.add_argument("--row", default=MES, choices=ROW_NAMES)
    parser.add_argument(
        "--wz-dir", type=Path, action="append",
        help="directory with <quarter>/wz-heft-<LL>-0-<YYYYMM>.xlsx (repeatable)",
    )
    args = parser.parse_args(argv)
    wz_dirs = args.wz_dir or [GERMANY_RAW_ROOT / "ba_wz_heft"]
    model = load_model(args.kreis_keys, args.file_date, wz_dirs)
    print(report(model, args.kreis_keys, args.row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
