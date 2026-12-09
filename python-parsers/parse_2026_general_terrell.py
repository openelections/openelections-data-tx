#!/usr/bin/env python3
"""Parse the Terrell County results workbook for the November 3, 2026 Texas
general election.

Sheet 'Precinct Results': Office | Candidate | ED Pct 1-4 | EV Pct 1-4 | Mail
Pct 1-4 | Provisional Ballots | totals. ED -> election_day, EV -> early_voting,
Mail -> absentee; votes is their sum per precinct. Provisional ballots are
reported only as a county-wide count per candidate and cannot be assigned to a
precinct, so they are not included. Cells that are blank or '***' are treated
as not applicable; a precinct row is written only when at least one method
has a value. The workbook has no party labels.

Usage:
  uv run python3 python-parsers/parse_2026_general_terrell.py SOURCE.xlsx
"""

import os
import re
import sys
import warnings

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows, check_rows  # noqa: E402

warnings.filterwarnings("ignore")
METHOD = {"ED": "election_day", "EV": "early_voting", "Mail": "absentee"}


def main():
    wb = openpyxl.load_workbook(sys.argv[1], data_only=True)
    data = list(wb["Precinct Results"].iter_rows(values_only=True))
    cols = {}
    for j, h in enumerate(data[0]):
        m = re.match(r"^(ED|EV|Mail) Pct (\d+)$", str(h or ""))
        if m:
            cols[j] = (METHOD[m.group(1)], m.group(2))
    precincts = sorted({p for _, p in cols.values()}, key=int)
    by = {p: [] for p in precincts}
    for r in data[1:]:
        if not r[0] or not r[1]:
            continue
        office, district = normalize_office(str(r[0]).replace("U. S.", "U.S."))
        for p in precincts:
            rec = dict(precinct=p, office=office, district=district, party="", candidate=str(r[1]).strip())
            have = False
            for j, (f, pp) in cols.items():
                if pp != p:
                    continue
                v = r[j]
                if v is None or str(v).strip() in ("", "***"):
                    rec[f] = ""
                else:
                    rec[f] = int(v)
                    have = True
            if not have:
                continue
            rec["votes"] = sum(rec[f] for f in METHOD.values() if rec.get(f) not in ("", None))
            by[p].append(rec)
    rows = [r for p in precincts for r in by[p]]
    bad = check_rows(rows, "Terrell")
    out, n = write_rows("Terrell", rows)
    print(f"Terrell: {n} rows, {bad} sum mismatches -> {out}")


if __name__ == "__main__":
    main()
