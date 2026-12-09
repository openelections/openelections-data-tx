#!/usr/bin/env python3
"""Sanity checks for 2026 general precinct CSVs: duplicate keys, method sums,
office list, precinct count, and statewide-race county totals."""
import csv, sys, collections, glob, os

def check(path, show_offices=False):
    rows = list(csv.DictReader(open(path)))
    parts = os.path.basename(path).split("__"); name = parts[3] if len(parts) > 3 else os.path.basename(path)
    keys = collections.Counter((r["precinct"], r["office"], r["district"], r["party"], r["candidate"]) for r in rows)
    dups = [k for k, c in keys.items() if c > 1]
    methods = [f for f in rows[0].keys() if f in ("absentee","mail","early_voting","election_day","provisional","limited")] if rows else []
    bad = 0
    for r in rows:
        ms = [r[m] for m in methods if r[m] != ""]
        if r["votes"] == "":
            continue
        if ms and sum(int(x) for x in ms) != int(r["votes"]):
            bad += 1
    precs = {r["precinct"] for r in rows}
    offices = collections.Counter((r["office"], r["district"]) for r in rows)
    tot = collections.defaultdict(int)
    for r in rows:
        if r["office"] in ("Governor", "U.S. Senate") and r["party"] in ("REP", "DEM"):
            tot[(r["office"], r["party"])] += int(r["votes"])
    empty = sum(1 for r in rows if r["votes"] == "")
    print(f"{name}: rows={len(rows)} precincts={len(precs)} offices={len(offices)} dups={len(dups)} sumbad={bad} empty={empty} "
          f"Gov R/D={tot[('Governor','REP')]}/{tot[('Governor','DEM')]} Sen R/D={tot[('U.S. Senate','REP')]}/{tot[('U.S. Senate','DEM')]}")
    for d in dups[:3]:
        print("   dup:", d)
    if show_offices:
        for (o, d), c in sorted(offices.items()):
            print(f"     {c:6d} {o} | {d}")

if __name__ == "__main__":
    show = "-o" in sys.argv
    files = [a for a in sys.argv[1:] if a != "-o"] or sorted(glob.glob("2026/counties/20261103__*.csv"))
    for f in files:
        check(f, show)
