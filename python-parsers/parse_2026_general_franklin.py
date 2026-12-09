#!/usr/bin/env python3
"""Parse the Franklin County results PDF for the November 3, 2026 Texas general
election.

Wide text table: race title lines, then candidate rows '<NAME> (R|D|L|G|W)'
followed by 29 numbers: ABBM for precincts 101..402 + ABBM TOTAL, EV-P for the
8 precincts + EV-P TOTAL, ABBM/EV TOTAL, ED for the 8 precincts + ED TOTAL,
GRAND TOTAL. Per-precinct values give absentee / early_voting / election_day;
the sums are checked against the printed totals.

Usage:
  uv run python3 python-parsers/parse_2026_general_franklin.py SOURCE.pdf
"""

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows, check_rows, drop_empty_races  # noqa: E402

PRECINCTS = ["101", "102", "201", "202", "301", "302", "401", "402"]
PARTY = {"R": "REP", "D": "DEM", "L": "LIB", "G": "GRN"}
ROW_RE = re.compile(r"^(\S.*?)\s+((?:\d[\d,]*\s+){28}\d[\d,]*)\s*$")
EXPAND = [(r"\bSC\b", "SUPREME COURT"), (r"\bCCA\b", "COURT OF CRIMINAL APPEALS"),
          (r"\bPLC\b", "PLACE"), (r"\bCA DIST\b", "COURT OF APPEALS DISTRICT"),
          (r"\bACCTS\b", "ACCOUNTS"), (r"\bOFC\b", "OFFICE"), (r"\bCOMMISSIONER OF AG\b", "COMMISSIONER OF AGRICULTURE"),
          (r"^US REP DIST", "U.S. REPRESENTATIVE DISTRICT"), (r"^STATE REP DIST", "STATE REPRESENTATIVE DISTRICT")]


def main():
    text = subprocess.run(["pdftotext", "-layout", sys.argv[1], "-"], capture_output=True, text=True).stdout
    rows, title, bad_tot = [], None, 0
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            continue
        m = ROW_RE.match(s)
        if m and title:
            name = m.group(1).strip()
            v = [int(x.replace(",", "")) for x in m.group(2).split()]
            ab, ev, ed = v[0:8], v[9:17], v[19:27]
            if sum(ab) != v[8] or sum(ev) != v[17] or sum(ed) != v[27] or v[8] + v[17] + v[27] != v[28]:
                bad_tot += 1
                print(f"  TOTALS MISMATCH: {name} {v}")
            pm = re.match(r"^(.*?)\s*\(([RDLGW])\)$", name)
            party, cand = "", name
            if pm:
                cand = pm.group(1).strip()
                if pm.group(2) == "W":
                    cand += " (W)"
                else:
                    party = PARTY[pm.group(2)]
            office, district = normalize_office(title)
            for i, p in enumerate(PRECINCTS):
                rows.append(dict(precinct=p, office=office, district=district, party=party, candidate=cand,
                                 votes=ab[i] + ev[i] + ed[i], absentee=ab[i], early_voting=ev[i],
                                 election_day=ed[i]))
            continue
        if re.search(r"\d", s) and re.search(r"\s{2,}\d", s):
            continue  # header / other numeric lines
        if s.isupper() and not re.match(r"^(ABBM|OFFICIAL|FRANKLIN|NOVEMBER|ABSENTEE|EARLY VOTING|ELECTION DAY)", s):
            t = s
            for pat, rep in EXPAND:
                t = re.sub(pat, rep, t)
            title = t
    rows.sort(key=lambda r: PRECINCTS.index(r["precinct"]))
    rows = drop_empty_races(rows)
    bad = check_rows(rows, "Franklin")
    out, n = write_rows("Franklin", rows)
    print(f"Franklin: {n} rows, {bad} sum mismatches, {bad_tot} total mismatches -> {out}")


if __name__ == "__main__":
    main()
