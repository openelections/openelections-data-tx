#!/usr/bin/env python3
"""Parse the Glasscock County one-page results PDF for the November 3, 2026
Texas general election.

The top table gives per-precinct Mail-in, in-person Early, Election Day voters,
registered voters and # voted. The race table lists candidate rows with total
votes for Precincts #1-#4, the county total, and a county-only early-voting
total (not split by precinct, so not used). Office labels are wrapped,
vertically centered text beside each candidate group and cannot be paired
reliably by position, so races are assigned in order from RACES below
(transcribed from the source page; candidate counts are checked).

Usage:
  uv run python3 python-parsers/parse_2026_general_glasscock.py SOURCE.pdf
"""

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows, check_rows  # noqa: E402

RACES = [
    ("United States Senator", 7), ("U. S. Representative, District 11", 2), ("Governor", 7),
    ("Lieutenant Governor", 6), ("Attorney General", 3), ("Comptroller of Public Accounts", 4),
    ("Commissioner of the General Land Office", 3), ("Commissioner of Agriculture", 3),
    ("Railroad Commissioner", 3), ("Chief Justice, Supreme Court", 2),
    ("Justice, Supreme Court, Place 2, Unexpired Term", 2), ("Justice, Supreme Court, Place 7", 2),
    ("Justice, Supreme Court, Place 8", 2), ("Judge, Court of Criminal Appeals, Place 3", 3),
    ("Judge, Court of Criminal Appeals, Place 4", 2), ("Judge, Court of Criminal Appeals, Place 9", 2),
    ("State Senator, District 31", 2), ("State Representative, District 72", 2),
    ("Chief Justice, 15th Court of Appeals District", 2),
    ("Justice, 15th Court of Appeals District, Place 2", 2),
    ("Justice, 15th Court of Appeals District, Place 3", 2),
    ("Justice, 11th Court of Appeals District, Place 2", 1),
    ("District Judge, 118th Judicial District", 1), ("County Judge", 1),
    ("District and County Clerk", 1), ("County Treasurer", 1),
    ("County Commissioner, Precinct No. 2", 1), ("County Commissioner, Precinct No. 4", 1),
    ("Justice of the Peace", 2),
]
ROW_RE = re.compile(r"^(.*?\S)\s{2,}(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+(?:\.\d+)?)\b")


def main():
    text = subprocess.run(["pdftotext", "-layout", sys.argv[1], "-"], capture_output=True, text=True).stdout
    stats, cands = {}, []
    for ln in text.splitlines():
        m = ROW_RE.match(ln.strip())
        if not m:
            continue
        label = re.sub(r"^.*\s{2,}", "", m.group(1)).strip()
        nums = [m.group(i) for i in range(2, 8)]
        pm = re.match(r"^Precinct #(\d)$", label)
        if pm:
            mail, early, ed, reg, voted = (int(x) for x in nums[:5])
            stats[pm.group(1)] = dict(mail=mail, early=early, ed=ed, reg=reg, voted=voted)
        elif label == "County of Glasscock":
            continue
        else:
            cands.append((label, [int(x) for x in nums[:5]]))
    assert sum(n for _, n in RACES) == len(cands), (sum(n for _, n in RACES), len(cands))
    rows = []
    i = 0
    for title, n in RACES:
        office, district = normalize_office(title)
        for name, v in cands[i:i + n]:
            if sum(v[:4]) != v[4]:
                print(f"  TOTAL MISMATCH {name}: {v}")
            wm = re.match(r"^Write-in \((.*?)\)?$", name)
            cand = f"{wm.group(1)} (W)" if wm else name
            for k, p in enumerate(["1", "2", "3", "4"]):
                rows.append(dict(precinct=p, office=office, district=district, party="", candidate=cand,
                                 votes=v[k]))
        i += n
    out_rows = []
    for p in ["1", "2", "3", "4"]:
        st = stats[p]
        out_rows.append(dict(precinct=p, office="Registered Voters", district="", party="", candidate="",
                             votes=st["reg"]))
        out_rows.append(dict(precinct=p, office="Ballots Cast", district="", party="", candidate="",
                             votes=st["voted"], absentee=st["mail"], early_voting=st["early"],
                             election_day=st["ed"]))
        out_rows += [r for r in rows if r["precinct"] == p]
    # drop zero races (county commissioner precincts not on a ballot)
    from general_2026 import drop_empty_races
    out_rows = drop_empty_races(out_rows)
    bad = check_rows(out_rows, "Glasscock")
    out, n = write_rows("Glasscock", out_rows)
    print(f"Glasscock: {n} rows, {bad} sum mismatches -> {out}")


if __name__ == "__main__":
    main()
