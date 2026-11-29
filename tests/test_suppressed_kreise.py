"""Interval propagation behind the analysis of suppressed Kreis values
(src.analysis.suppressed_kreise), on hand-made cells."""

from datetime import date

import pytest

from src.analysis.suppressed_kreise import INF, Contradiction, propagate


Q = date(1999, 3, 31)


def cell(level: str, region: str, row: str) -> tuple:
    return (level, region, row, Q)


def test_land_residual_and_own_table_combine_to_exact_values() -> None:
    # Land 99 has Kreise x (suppressed) and y (published); in Kreis x the
    # group g is hidden, its sibling h too, their aggregate c is published.
    land_g, land_h = cell("L", "99", "g"), cell("L", "99", "h")
    xg, xh, xc = cell("K", "99001", "g"), cell("K", "99001", "h"), cell("K", "99001", "c")
    yg, yh = cell("K", "99002", "g"), cell("K", "99002", "h")
    values = {
        land_g: [70, 70], land_h: [30, 30],
        xg: [0, INF], xh: [0, INF], xc: [55, 55],
        yg: [20, 20], yh: [25, 25],
    }
    own_table = [(xc, (xg, xh), "table")]
    propagate(values, own_table)
    assert values[xg] == [0, 55]  # (b) alone: an upper bound
    land = [(land_g, (xg, yg), "kreise_to_land"), (land_h, (xh, yh), "kreise_to_land")]
    propagate(values, own_table + land)
    assert values[xg] == [50, 50] and values[xh] == [5, 5]


def test_inconsistent_published_values_are_reported() -> None:
    # c = a + b with c = 10, a = 8 and b at least 5 cannot hold.
    values = {cell("K", "1", "c"): [10, 10], cell("K", "1", "a"): [8, 8], cell("K", "1", "b"): [5, INF]}
    with pytest.raises(Contradiction):
        propagate(values, [(cell("K", "1", "c"), (cell("K", "1", "a"), cell("K", "1", "b")), "table")])
