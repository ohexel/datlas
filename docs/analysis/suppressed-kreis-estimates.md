# Suppressed Kreis values: Wolfsburg, Ingolstadt, Passau

Analysis of 29 Nov 2026, branch `analysis/suppressed-kreis-estimates`. Own
calculations from published BA tables; nothing here is loaded or shown on the
map. Script: `src/analysis/suppressed_kreise.py`.

## What the BA hides, and why

In the Regionalreport files for 31 Mar 2026 the BA suppresses (`*`) the group
"Metall- und Elektroindustrie sowie Stahlindustrie" (WZ 24–30, 32, 33; *MES*
below) in all five quarters for three Kreise. In each case it also hides one
or two neighbouring cells, so that the group cannot be computed by
subtraction within the table:

| Kreis | Suppressed in table 2.3 (all five quarters) |
|---|---|
| Wolfsburg, Stadt (03103) | A, C, MES, intermediate goods, sector B–F |
| Ingolstadt, Stadt (09161) | B,D,E, C, MES |
| Passau, Stadt (09262) | MES, intermediate goods |

The Landkreis Passau (09275) is published (MES 11,649 on 31 Mar 2026); the
suppressed "Passau" of ADR 020 is the city.

The BA's statistical secrecy (§ 281 (3) SGB III with § 16 BStatG) includes
a dominance rule: a cell is withheld when the largest single establishment
holds more than a set share of it, because the number would then effectively
disclose that establishment, plus secondary suppression of cells that would
reveal it by difference ([BA, Statistische
Geheimhaltung](https://statistik.arbeitsagentur.de/DE/Navigation/Grundlagen/Rechtsgrundlagen/Statistische-Geheimhaltung/Statistische-Geheimhaltung-Nav.html)).
The pattern above fits that rule: one large employer per city.

## Method

Every cell is an integer interval; published cells are points, suppressed
cells start at [0, ∞). Each identity "aggregate = sum of parts" narrows the
intervals until nothing changes.

- **(b) Broader grouping within the Kreis.** Table 2.3 sums up: total = A +
  B–F + G–U + unassigned; B–F = B,D,E + C + F; C = consumer goods + MES +
  intermediate goods; G–U = its twelve rows; N = N without temporary agency
  work + temporary agency work. On its own this gives an **upper bound**,
  because the other hidden cells are only known to be ≥ 0.
- **(a) One level up.** For each row, the Land value (summed from the WZ
  divisions in the Land's booklet) minus the Land's published Kreise leaves
  the sum of the suppressed Kreise. If one Kreis of the Land is suppressed,
  that is its value; if two are, their sum.
- **(a)+(b)** combines both. A suppressed cell's Land residual can fix a
  sibling inside the Kreis's own table, which then fixes another Kreis of the
  same Land.
- For contrast: **Land share × Kreis total**, the estimate that ignores where
  the employers are.

Every identity was first checked on cells that were all published: 3,888
identities in table 2.3 and 115 Σ Kreise = Land identities for Niedersachsen
and Bayern, with no exception. The script excludes a Land and quarter where a
published Σ Kreise = Land fails. That is the case for Hessen on 31 Mar 2026,
where the gap in every row equals Hanau's published values (see the memo on
the boundary change).

Inputs: the 400 Regionalreport files of 31 Mar 2026 in
`data/raw/germany/ba_regionalreport/2026-03-31/` (five quarters each), the
booklets in `data/raw/germany/ba_wz_heft/` (31 Mar 2025 and 2026), and six more
booklets downloaded for this analysis: Niedersachsen (03) and Bayern (09) on
30 Jun, 30 Sep and 31 Dec 2025. Without them, (a) and (a)+(b) are computed
for two quarters only, and (b) for all five.

```
uv run python -m src.analysis.suppressed_kreise 03103 09161 09262 \
    --wz-dir data/raw/germany/ba_wz_heft --wz-dir <dir with the six booklets>
```

## Results: employees in metal, electrical and steel (MES)

Employees subject to social insurance at place of work.

### Wolfsburg, Stadt (03103)

| Quarter | (b) own table | (a) Land residual | (a)+(b) | Land share × total |
|---|---|---|---|---|
| 31 Mar 2026 | ≤ 63,855 | 63,705 | **63,705** | 12,864 |
| 31 Dec 2025 | ≤ 64,487 | 64,342 | **64,342** | 13,035 |
| 30 Sep 2025 | ≤ 65,348 | 65,198 | **65,198** | 13,303 |
| 30 Jun 2025 | ≤ 65,642 | 65,492 | **65,492** | 13,385 |
| 31 Mar 2025 | ≤ 66,552 | 66,402 | **66,402** | 13,647 |

Wolfsburg is the only Kreis in Niedersachsen with MES suppressed, so (a)
alone is exact. (b) alone is already within 150 of it: what separates the
bound from the value is agriculture (37) and intermediate goods (113), both
hidden only to protect MES. The two routes agree exactly in all five
quarters. MES is 57 % of all jobs in Wolfsburg (63,705 of 111,492).

### Ingolstadt, Stadt (09161)

| Quarter | (b) own table | (a) Land residual | (a)+(b) | Land share × total |
|---|---|---|---|---|
| 31 Mar 2026 | ≤ 44,116 | ≤ 48,500 (with Passau) | **42,915** | 15,442 |
| 31 Dec 2025 | ≤ 44,837 | ≤ 49,277 | **43,640** | 15,751 |
| 30 Sep 2025 | ≤ 45,080 | ≤ 49,597 | **43,883** | 15,963 |
| 30 Jun 2025 | ≤ 44,862 | ≤ 49,384 | **43,688** | 16,038 |
| 31 Mar 2025 | ≤ 45,150 | ≤ 49,737 | **43,984** | 16,369 |

### Passau, Stadt (09262)

| Quarter | (b) own table | (a) Land residual | (a)+(b) | Land share × total |
|---|---|---|---|---|
| 31 Mar 2026 | ≤ 5,952 | ≤ 48,500 (with Ingolstadt) | **5,585** | 6,346 |
| 31 Dec 2025 | ≤ 6,023 | ≤ 49,277 | **5,637** | 6,419 |
| 30 Sep 2025 | ≤ 6,125 | ≤ 49,597 | **5,714** | 6,529 |
| 30 Jun 2025 | ≤ 6,119 | ≤ 49,384 | **5,696** | 6,516 |
| 31 Mar 2025 | ≤ 6,162 | ≤ 49,737 | **5,753** | 6,563 |

In Bayern, MES is suppressed for both cities, so (a) gives only their sum
(48,500 on 31 Mar 2026). It splits through Passau's own table: C (7,016) minus
consumer goods (1,064) leaves MES + intermediate goods = 5,952; intermediate
goods are suppressed only in Passau within Bayern, so their Land residual
(367) is Passau's value; MES = 5,585. Ingolstadt then gets 48,500 − 5,585 =
42,915. Its own table says MES = 44,116 − B,D,E, so B,D,E (energy, water,
waste) is 1,201. That is plausible for a city with its own utility, and
steady across quarters (1,166 to 1,201). Shares of all jobs: Ingolstadt 43 %,
Passau 14 %.

### Reading the contrast column

The Land share is wrong by a factor of 3 to 5 for Wolfsburg and Ingolstadt,
the very cities whose values are hidden because a single employer
dominates. Any top-down estimate of a suppressed single-employer Kreis
should be treated as useless. For Passau, where MES is only 14 % of jobs, it
happens to come close.

## (c) Company figures: orders of magnitude, not estimates

These are the largest employers in the group, as reported by the companies
or the press. They bound plausibility claims; they are not comparable
one-to-one with the BA counts (company figures may include other group
companies at the site and employees outside the Kreis; the BA counts
employees subject to social insurance at the establishment's place of work,
by its WZ code; temporary agency workers count in N, not MES).

| Site | Figure | Date, source | Kreis MES (a)+(b) |
|---|---|---|---|
| Volkswagen AG, Werk Wolfsburg | approx. 70,000 employees ("Employees: approx. 70,000", of which 11,500 in technical development) | 1 Mar 2024, [VW newsroom, Wolfsburg plant](https://www.volkswagen-newsroom.com/en/wolfsburg-plant-the-heart-of-the-vw-brand-6811); a [Statista chart](https://de.statista.com/infografik/amp/32982/volkswagen-standorte-und-anzahl-der-beschaeftigten-in-deutschland) after auto motor und sport gives about 60,500 | 63,705 – 66,402 |
| Audi AG, Ingolstadt | about 40,000 employees | 31 Dec 2025, [Audi in Ingolstadt 2026](https://uploads.audi-mediacenter.com/system/production/uploaded_files/36747/file/8d718c21f764d891d793258934b2bcb820629c7b/260317_Audi_in_Ingolstadt_2026_EN.pdf?1773657493) | 42,915 – 43,984 |
| ZF Friedrichshafen, Passau (Grubweg, Patriching; both in the city) | about 4,000 (city plants); about 4,500 with the Thyrnau plant in the Landkreis | [Wikipedia: ZF Passau](https://de.wikipedia.org/wiki/ZF_Passau); [Wirtschaftsforum Passau](https://www.wifo-passau.de/mitglieder/zf-friedrichshafen-ag/); undated | 5,585 – 5,753 |

The company pages themselves could not be opened from the sandbox (network
approval pending for www.volkswagen-newsroom.com, www.audi.com and
press.zf.com); the figures above are as quoted by the search results for
those pages. Check them before quoting them in public.

Plausibility claims these support:

- Wolfsburg: the group is in the order of the VW plant's workforce (60,000
  to 70,000). An estimate far below 60,000 or above 70,000 would need an
  explanation. VW's own job cuts since 2023 fit the fall from 66,402 to
  63,705 within a year.
- Ingolstadt: Audi alone accounts for about 40,000; the computed 42,915
  leaves about 3,000 for all other metal, electrical and steel employers in
  the city, which is modest for a city of this size.
- Passau: ZF's city plants make up roughly 70 % of the computed 5,585, enough
  to trigger the dominance rule.

## Before using these numbers

- **Publication.** The exact values reconstruct numbers that the BA withheld
  to protect single establishments. The BA's terms allow own calculations if
  they are labelled as such, but publishing exact figures on the public map
  or in this public repository would undo the protection the BA applied.
  Options: keep the grey "von der BA geheimgehalten" and add the company's
  own published figure as context; show a rounded range labelled "eigene
  Berechnung" (e.g. "über 60.000"); or publish the exact values. This branch
  is not pushed until that is decided.
- **Map scale.** At 57 % and 43 %, Wolfsburg and Ingolstadt would lie above
  the top of the fixed 0–40 % scale (ADR 020).
- **Exactness depends on the identities.** They held without exception in the
  files used here; a revision or a boundary change can break them, which is
  why the script refuses a Land and quarter where a published Σ Kreise =
  Land fails.
