#!/usr/bin/env python3
"""Parse Comal County's 'Detailed Results Report' PDF for the March 3, 2026
Texas primary.

Each page repeats the report header and the precinct number, then race blocks:
title, 'Vote For N', a column header (Absentee Voting, Early Voting, Election
Day Voting, TOTAL), candidate rows '<name> (DEMOCRATIC PARTY) a e d total' and
Total Votes Cast / Over Votes / Under Votes / Ballots Cast rows. Each race's
candidates are checked against its Total Votes Cast row.

Usage:
  uv run python3 python-parsers/parse_2026_primary_comal.py SOURCE.pdf -o OUT.csv
"""

import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers_2026 import normalize_office, precinct_name, write_county_csv  # noqa: E402

FIELDS = ["county", "precinct", "office", "district", "party", "candidate",
          "votes", "absentee", "early_voting", "election_day"]
ROW = re.compile(r"^\s*(.*?\S)\s{2,}([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s*$")
PARTY = re.compile(r"\s*\((DEMOCRATIC|REPUBLICAN) PARTY\)\s*$")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args()
    text = subprocess.run(["pdftotext", "-layout", a.pdf, "-"], capture_output=True, text=True, check=True).stdout
    rows, problems = [], []
    precinct = office = None
    race, buf = [], []
    for page in text.split("\f"):
        lines = [ln for ln in page.splitlines() if ln.strip()]
        i = next((i for i, ln in enumerate(lines) if ln.startswith("March 03, 2026")), None)
        if i is None:
            if lines:
                problems.append(f"no date line: {lines[0][:80]}")
            continue
        new = precinct_name(lines[i + 1])
        if new != precinct:
            precinct, office = new, None
        prev = None
        for ln in lines[i + 2:]:
            st = ln.strip()
            if "Last Updated:" in st or st == "Election Day" or st.startswith("Absentee Voting Early"):
                continue
            if re.match(r"Vote For \d+", st):
                title = prev or ""
                m = re.match(r"^(REP|DEM)\s*(?=Proposition)", title)
                race_party = m.group(1) if m else ""
                office = normalize_office(title[m.end():] if m else title)
                race, buf = [], []
                continue
            m = ROW.match(ln)
            if not m:
                prev = st
                if office:
                    buf.append(st)
                continue
            if office is None:
                continue
            name = m.group(1)
            ab, ev, ed, tot = (int(x.replace(",", "")) for x in m.groups()[1:])
            if name == "Total Votes Cast":
                sums = tuple(sum(r[f] for r in race) for f in FIELDS[7:]) + (sum(r["votes"] for r in race),)
                if sums != (ab, ev, ed, tot):
                    problems.append(f"{precinct} {office}: candidates {sums} != total {(ab, ev, ed, tot)}")
                continue
            if name in ("Over Votes", "Under Votes"):
                continue
            if name == "Ballots Cast":
                office, buf = None, []
                continue
            pm = PARTY.search(name)
            if ab + ev + ed != tot:
                problems.append(f"{precinct} {office} {name}: methods do not sum")
            if buf:
                problems.append(f"{precinct} {office} {name}: stray text {buf}")
                buf = []
            r = dict(precinct=precinct, office=office[0], district=office[1],
                     party={"D": "DEM", "R": "REP"}[pm.group(1)[0]] if pm else race_party,
                     candidate=PARTY.sub("", name), votes=tot, absentee=ab, early_voting=ev, election_day=ed)
            race.append(r)
            rows.append(r)
    write_county_csv(a.out, "Comal", rows, FIELDS)
    for p in problems[:15]:
        print("  PROBLEM", p)
    print(f"Comal: {len(rows)} rows, {len(problems)} problems -> {a.out}")


if __name__ == "__main__":
    main()
