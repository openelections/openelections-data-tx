#!/usr/bin/env python3
"""Parse Electionware 'Table of Contents' Excel exports (one sheet per contest)
for the November 3, 2026 Texas general election.

Sheet 'Registered Voters': Precinct, Registered Voters, [method columns],
Ballots Cast, Voter Turnout. Contest sheets: row 1 title '<office> (Vote For
N)', row 2 choice names spanning their column groups, row 3 sub-headers
('Registered Voters', then per choice the method columns and 'Total Votes',
then a final 'Total'), one row per precinct, a 'Total:' row.

Usage:
  uv run python3 python-parsers/parse_2026_general_xlsx_ew.py -c COUNTY SOURCE.xlsx
"""

import argparse
import os
import re
import sys
import warnings

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, party_code, to_int, write_rows, check_rows  # noqa: E402
from helpers_2026 import precinct_name  # noqa: E402

warnings.filterwarnings("ignore")

SUB = [
    (r"provisional", "provisional"),
    (r"^absentee|^mail|(?:ballot|vote) by mail", "absentee"),
    (r"^early", "early_voting"),
    (r"^election", "election_day"),
    (r"^total votes$|^total$", "total"),
]
PARTY_SUFFIX_RE = re.compile(r"^(.+?)\s*\((REP|DEM|LIB|GRN|IND)\)$")
PARTY_RE = re.compile(r"^(REP|DEM|LIB|GRN|IND)\s+(.+)$")


def sub_field(h):
    h = (h or "").strip().lower()
    for pat, f in SUB:
        if re.search(pat, h):
            return f
    return None


def clean_title(t):
    t = re.sub(r"\(\s*(?:Vote For|Voter Turnout)?\s*\d+\s*\)\s*$", "", str(t)).strip()
    # Fort Bend repeats the district: 'DISTRICT 7 District 7'
    t = re.sub(r"(DISTRICT\s+(\d+))\s+District\s+\2\b", r"\1", t, flags=re.I)
    return t


def parse(path, county):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows, anomalies, stats = [], [], []
    for ws in wb.worksheets:
        ws.reset_dimensions()  # some exports declare a 1-cell sheet size
        data = [list(r) for r in ws.iter_rows(values_only=True)]
        if ws.title == "Table of Contents" or not data:
            continue
        if ws.title == "Registered Voters":
            hdr = [str(h or "").strip() for h in data[0]]
            for r in data[1:]:
                if not r[0] or str(r[0]).startswith("Total"):
                    continue
                p = precinct_name(str(r[0]))
                rec = dict(zip(hdr, r))
                stats.append(dict(precinct=p, office="Registered Voters", district="", party="",
                                  candidate="", votes=to_int(rec["Registered Voters"])))
                bc = dict(precinct=p, office="Ballots Cast", district="", party="", candidate="",
                          votes=to_int(rec["Ballots Cast"]))
                for h, v in rec.items():
                    f = sub_field(h)
                    if f and f != "total" and v not in ("N/A", None, ""):
                        bc[f] = bc.get(f, 0) + to_int(v)
                stats.append(bc)
            continue
        title = clean_title(data[0][0])
        office = normalize_office(title)
        names, subs = data[1], data[2]
        # choice groups: start columns of non-empty names in row 2
        starts = [i for i, v in enumerate(names) if v not in (None, "")]
        groups = []
        for j, s in enumerate(starts):
            e = starts[j + 1] if j + 1 < len(starts) else len(subs)
            cols = {}
            for c in range(s, e):
                f = sub_field(subs[c]) if c < len(subs) else None
                if f:
                    cols.setdefault(f, []).append(c)
                    if f == "total":
                        break
            if "total" not in cols:
                anomalies.append(("no total col", f"{ws.title} {names[s]}"))
                continue
            groups.append((str(names[s]).strip(), cols))
        for r in data[3:]:
            if not r or r[0] in (None, "") or str(r[0]).startswith("Total"):
                continue
            p = precinct_name(str(r[0]))
            for name, cols in groups:
                party = ""
                m = PARTY_RE.match(name)
                m2 = PARTY_SUFFIX_RE.match(name)
                if m:
                    party, name = party_code(m.group(1)), m.group(2).strip()
                elif m2:
                    party, name = party_code(m2.group(2)), m2.group(1).strip()
                low = name.lower()
                if low in ("overvotes", "over votes"):
                    name = "Over Votes"
                elif low in ("undervotes", "under votes"):
                    name = "Under Votes"
                rec = dict(precinct=p, office=office[0], district=office[1], party=party,
                           candidate=name, votes=to_int(r[cols["total"][0]]))
                for f, cs in cols.items():
                    if f != "total":
                        vals = [r[c] for c in cs]
                        if any(v in ("N/A", None, "") for v in vals):
                            continue
                        rec[f] = sum(to_int(v) for v in vals)
                rows.append(rec)
    # stats first per precinct
    order = []
    by = {}
    for r in stats + rows:
        if r["precinct"] not in by:
            by[r["precinct"]] = []
            order.append(r["precinct"])
        by[r["precinct"]].append(r)
    return [r for p in order for r in by[p]], anomalies


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--county", required=True)
    ap.add_argument("-o", "--out")
    ap.add_argument("xlsx")
    a = ap.parse_args()
    rows, anomalies = parse(a.xlsx, a.county)
    for kind, s in anomalies[:20]:
        print(f"  ANOMALY {kind}: {s[:170]}")
    bad = check_rows(rows, a.county)
    path, n = write_rows(a.county, rows, a.out)
    print(f"{a.county}: {n} rows, {len(anomalies)} anomalies, {bad} sum mismatches -> {path}")


if __name__ == "__main__":
    main()
