#!/usr/bin/env python3
"""Parse the Newton County official canvass PDF for the November 3, 2026 Texas
general election.

Three sections (Early Vote, Election Day, Grand Totals), each a transposed
table: voting boxes as columns ('Voting Box 1 2 ... 10 [11,13,21] 12 14 ... 23
Total'), candidates as rows ('Ken Paxton R  199 78 ...'), centered office
titles between race groups. Long labels wrap: the part before the numbers is on
the line above the value row and the rest on the line below.

Early Vote -> early_voting, Election Day -> election_day, Grand Totals ->
votes (checked against early + election day).

Usage:
  uv run python3 python-parsers/parse_2026_general_newton.py SOURCE.pdf
"""

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows, check_rows, drop_empty_races  # noqa: E402

BOXES = [str(i) for i in range(1, 11)] + ["11, 13, 21", "12"] + [str(i) for i in (14, 15, 16, 17, 18, 19, 20, 22, 23)]
NCOL = len(BOXES) + 1
NUMS_RE = re.compile(r"^(.*?)((?:\s+\d[\d,]*){%d})\s*$" % NCOL)
SECTIONS = {"Early Vote": "early_voting", "Election Day": "election_day", "Grand Totals": "votes"}
CATEGORY = {"FEDERAL", "STATE", "COUNTY", "DISTRICT", "JUDICIAL", "PRECINCT", "LOCAL"}
PARTY = {"R": "REP", "D": "DEM", "L": "LIB", "G": "GRN"}


def main():
    text = subprocess.run(["pdftotext", "-layout", sys.argv[1], "-"], capture_output=True, text=True).stdout
    lines = [ln.rstrip() for ln in text.replace("\f", "\n").splitlines()]
    data = {}  # (section) -> {(title, label): [values]}
    section, title = None, None
    consumed = set()
    nonblank = [i for i, ln in enumerate(lines) if ln.strip()]
    pos = {i: k for k, i in enumerate(nonblank)}
    for i in nonblank:
        if i in consumed:
            continue
        ln = lines[i]
        s = ln.strip()
        if s in SECTIONS:
            section = SECTIONS[s]
            continue
        if s.startswith(("Voting Box", "November 3", "Newton County", "Official Canvass")) or s in ("21", "11, 13,"):
            continue
        m = NUMS_RE.match(ln)
        if m:
            label = m.group(1).strip()
            vals = [int(x.replace(",", "")) for x in m.group(2).split()]
            if not label:
                k = pos[i]
                prev = lines[nonblank[k - 1]] if k > 0 else ""
                nxt = lines[nonblank[k + 1]] if k + 1 < len(nonblank) else ""
                parts = []
                if prev and not prev.startswith(" ") and not NUMS_RE.match(prev):
                    parts.append(prev.strip())
                if nxt and not nxt.startswith(" ") and not NUMS_RE.match(nxt):
                    parts.append(nxt.strip())
                    consumed.add(nonblank[k + 1])
                label = re.sub(r"-\s+", "-", " ".join(parts))
            key = (title if not label.startswith(("Registered Voters", "Ballots Counted", "Provisional"))
                   else "_stats", label)
            data.setdefault(section, {})[key] = vals
            continue
        if ln.startswith(" "):
            if s.upper() in CATEGORY or re.fullmatch(r"[A-Z ]+", s) and len(s.split()) == 1:
                continue
            # source typo: the Place 3 justice race is printed as 'Chief Justice'
            title = re.sub(r"^Chief Justice, (15th Court of Appeals District, Place \d)", r"Justice, \1", s)
        # left-aligned text without numbers: wrapped label fragment (handled above)
    rows, bad_tot = [], 0
    gt = data.get("votes", {})
    for key, tot in gt.items():
        ev = data.get("early_voting", {}).get(key)
        ed = data.get("election_day", {}).get(key)
        for b, box in enumerate(BOXES):
            if ev and ed and ev[b] + ed[b] != tot[b]:
                bad_tot += 1
                print(f"  EV+ED!=GT {key} box {box}: {ev[b]}+{ed[b]} vs {tot[b]}")
        if sum(tot[:-1]) != tot[-1]:
            print(f"  ROW TOTAL MISMATCH {key}")
        title, label = key
        for b, box in enumerate(BOXES):
            if title == "_stats":
                if label.startswith("Registered"):
                    rows.append(dict(precinct=box, office="Registered Voters", district="", party="",
                                     candidate="", votes=tot[b]))
                elif label.startswith("Ballots Counted"):
                    rows.append(dict(precinct=box, office="Ballots Cast", district="", party="",
                                     candidate="", votes=tot[b],
                                     early_voting=ev[b] if ev else "", election_day=ed[b] if ed else ""))
                continue
            office, district = normalize_office(title)
            pm = re.match(r"^(.*?)\s+([RDLG])$", label)
            party, cand = (PARTY[pm.group(2)], pm.group(1)) if pm else ("", label)
            cand = re.sub(r"^W/I\s+", "", cand)
            if cand != label and label.startswith("W/I"):
                cand += " (W)"
            rows.append(dict(precinct=box, office=office, district=district, party=party, candidate=cand,
                             votes=tot[b], early_voting=ev[b] if ev else "", election_day=ed[b] if ed else ""))
    order = {b: i for i, b in enumerate(BOXES)}
    rows.sort(key=lambda r: order[r["precinct"]])
    rows = drop_empty_races(rows)
    bad = check_rows(rows, "Newton")
    out, n = write_rows("Newton", rows)
    print(f"Newton: {n} rows, {bad} sum mismatches, {bad_tot} EV+ED!=GT -> {out}")


if __name__ == "__main__":
    main()
