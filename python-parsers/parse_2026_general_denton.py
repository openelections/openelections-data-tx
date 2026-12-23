#!/usr/bin/env python3
"""Parse the Denton/Hunt County fixed-width text export (Electionware table layout)
for the November 3, 2026 Texas general election.

Every field is 30 characters wide. The file is a sequence of blocks separated by
blank lines. The first block is turnout: 'Precinct | Registered Voters |
Ballots Cast | Voter Turnout'. Each race block: a centered title line ('<office>
(Vote For N)'), a line of choice names (each at the start of its column group),
a header line ('Precinct | Registered Voters | Absentee | Early | Election |
Choice Total | ... | Total'), precinct rows and a 'Totals:' row. The file has
no party labels.

Usage:
  uv run python3 python-parsers/parse_2026_general_denton.py SOURCE.txt [COUNTY]
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, to_int, write_rows, check_rows  # noqa: E402
from helpers_2026 import precinct_name  # noqa: E402

W = 30
SUB = {"absentee": "absentee", "early": "early_voting", "election": "election_day",
       "provisional": "provisional", "choice total": "votes"}


def fields(line):
    return [line[i:i + W].strip() for i in range(0, len(line), W)]


def main():
    county = sys.argv[2] if len(sys.argv) > 2 else "Denton"
    lines = open(sys.argv[1], encoding="latin-1").read().replace("\r", "").split("\n")
    blocks, cur = [], []
    for ln in lines:
        if ln.strip():
            cur.append(ln)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    stats, rows, anomalies = {}, [], []
    for b in blocks:
        hi = next((i for i, ln in enumerate(b) if ln.startswith("Precinct")), None)
        if hi is None:
            anomalies.append(("no header", b[0][:80]))
            continue
        hdr = fields(b[hi])
        data = [fields(ln) for ln in b[hi + 1:] if not ln.startswith("Total")]
        if hdr[:3] == ["Precinct", "Registered Voters", "Ballots Cast"]:
            for f in data:
                p = precinct_name(f[0])
                stats[p] = (to_int(f[1]), to_int(f[2]))
            continue
        title_lines = [ln.strip() for ln in b[:hi - 1] if ln.strip()]
        names = fields(b[hi - 1]) if hi >= 1 else []
        title = " ".join(title_lines)
        title = re.sub(r"\s*\(Vote For \d+\)\s*$", "", title, flags=re.I)
        if not title:
            anomalies.append(("no title", " | ".join(n for n in names if n)[:80]))
            continue
        office, district = normalize_office(title)
        groups = []  # (name, {field: col})
        cur_name = None
        for j, h in enumerate(hdr):
            if j < len(names) and names[j]:
                cur_name = names[j]
                groups.append((cur_name, {}))
            f = SUB.get(h.lower())
            if f and groups:
                groups[-1][1][f] = j
        for f in data:
            p = precinct_name(f[0])
            for name, cols in groups:
                if "votes" not in cols:
                    anomalies.append(("no total", f"{title} {name}"))
                    continue
                low = name.lower()
                cand = {"overvotes": "Over Votes", "undervotes": "Under Votes"}.get(low, name)
                rec = dict(precinct=p, office=office, district=district, party="", candidate=cand)
                for k, j in cols.items():
                    rec[k] = to_int(f[j]) if j < len(f) else 0
                rows.append(rec)
    by = {}
    for p, (reg, bc) in stats.items():
        by.setdefault(p, []).append(dict(precinct=p, office="Registered Voters", district="", party="",
                                         candidate="", votes=reg))
        by[p].append(dict(precinct=p, office="Ballots Cast", district="", party="", candidate="", votes=bc))
    for r in rows:
        by.setdefault(r["precinct"], []).append(r)
    out_rows = [r for p in by for r in by[p]]
    for kind, s in anomalies[:20]:
        print(f"  ANOMALY {kind}: {s}")
    bad = check_rows(out_rows, county)
    out, n = write_rows(county, out_rows)
    print(f"{county}: {n} rows, {len(anomalies)} anomalies, {bad} sum mismatches -> {out}")


if __name__ == "__main__":
    main()
