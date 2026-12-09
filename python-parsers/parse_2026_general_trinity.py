#!/usr/bin/env python3
"""Parse the Trinity County results workbook for the November 3, 2026 Texas
general election.

Sheet1: header row 'CANDIDATES | EARLY | 1 | 2 | ... | 21 | Prov/late mail |
TOTALS'; race title rows (filled with 'XXXX' placeholders) followed by
candidate rows. Precinct columns hold election-day votes only; early voting and
provisional/late mail ballots are county-wide columns. Those are written as
pseudo-precincts 'Early Voting' and 'Provisional/Late Mail' so the county totals
are preserved. Local races use only some columns; cells are read by column.

Usage:
  uv run python3 python-parsers/parse_2026_general_trinity.py SOURCE.xlsx
"""

import os
import re
import sys
import warnings

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows, check_rows  # noqa: E402

warnings.filterwarnings("ignore")
TITLES = {
    "US DISTRICT 10": "U.S. Representative, District 10",
    "LIEUTENANT GOV.": "Lieutenant Governor",
    "ATTORNEY GEN.": "Attorney General",
    "COMP OF PUB ACC.": "Comptroller of Public Accounts",
}


def is_filler(v):
    return isinstance(v, str) and re.fullmatch(r"X+", v.strip()) is not None


def main():
    wb = openpyxl.load_workbook(sys.argv[1], data_only=True)
    data = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    hi = next(i for i, r in enumerate(data) if r and r[0] == "CANDIDATES")
    hdr = data[hi]
    cols = {}
    for j, h in enumerate(hdr):
        if isinstance(h, (int, float)):
            cols[j] = str(int(h))
        elif isinstance(h, str) and h.strip().upper() == "EARLY":
            cols[j] = "Early Voting"
        elif isinstance(h, str) and h.strip().lower().startswith("prov"):
            cols[j] = "Provisional/Late Mail"
    order = [p for p in cols.values() if p[0].isdigit()] + ["Early Voting", "Provisional/Late Mail"]
    by = {p: [] for p in order}
    title = None
    for r in data[hi + 1:]:
        if not r or r[0] in (None, "") or is_filler(r[0]):
            continue
        name = str(r[0]).strip()
        rest = [v for v in r[1:] if v not in (None, "")]
        if rest and all(is_filler(v) for v in rest):
            title = TITLES.get(name, name)
            continue
        if title is None:
            continue
        office, district = normalize_office(title)
        cand = re.sub(r"^WRITE IN\s+", "", name)
        if cand != name:
            cand += " (W)"
        for j, p in cols.items():
            v = r[j] if j < len(r) else None
            if v in (None, "") or is_filler(v):
                continue
            rec = dict(precinct=p, office=office, district=district, party="", candidate=cand,
                       votes=int(v))
            if p[0].isdigit():
                rec["election_day"] = int(v)
            by[p].append(rec)
    rows = [r for p in order for r in by[p]]
    bad = check_rows(rows, "Trinity")
    out, n = write_rows("Trinity", rows)
    print(f"Trinity: {n} rows, {bad} sum mismatches -> {out}")


if __name__ == "__main__":
    main()
