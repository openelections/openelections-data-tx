#!/usr/bin/env python3
"""Fill missing party labels in 2026 general county precinct files whose
sources print none (El Paso, Galveston, Gregg, Hood, Parker, Denton, Comal,
Collingsworth, Terrell, Trinity, Glasscock, ...).

A lookup is built from every county file that does carry parties:
(office, district, candidate surname) -> party. Only races that cross county
lines can be matched (federal, statewide, judicial districts, legislature), and
a key is used only if every county that has it agrees on one party. Rows for
Over/Under Votes, Write-ins and write-in candidates ('(W)') are left blank.

Usage:
  uv run python3 python-parsers/fill_party_2026_general.py [--dry-run] [FILE ...]
  (no FILE: every 2026/counties/20261103__tx__general__*__precinct.csv)
"""

import argparse
import csv
import glob
import os
import re
from collections import defaultdict
from difflib import get_close_matches

HERE = os.path.dirname(os.path.abspath(__file__))
PATTERN = os.path.join(HERE, "..", "2026", "counties", "20261103__tx__general__*__precinct.csv")
SKIP = {"Over Votes", "Under Votes", "Write-ins", ""}
SUFFIX = {"JR", "SR", "II", "III", "IV"}


def name_toks(name):
    n = re.sub(r"\(.*?\)|\".*?\"|“.*?”", " ", name.upper())
    return [t for t in re.split(r"[\s.,]+", n) if t and t not in SUFFIX]


def surname(name):
    toks = name_toks(name)
    return toks[-1] if toks else ""


def key(r):
    return (r["office"], r["district"], surname(r["candidate"]))


def full_key(r):
    toks = name_toks(r["candidate"])
    return (r["office"], r["district"], toks[0] if toks else "", surname(r["candidate"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("files", nargs="*")
    a = ap.parse_args()
    allfiles = sorted(glob.glob(PATTERN))
    seen, seen_full = defaultdict(set), defaultdict(set)
    for f in allfiles:
        with open(f, newline="") as fh:
            for r in csv.DictReader(fh):
                if r["party"] and r["candidate"] not in SKIP and "(W)" not in r["candidate"]:
                    seen[key(r)].add(r["party"])
                    seen_full[full_key(r)].add(r["party"])
    lookup = {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}
    lookup_full = {k: next(iter(v)) for k, v in seen_full.items() if len(v) == 1}
    by_race = defaultdict(list)
    for (o, d, sn) in lookup:
        by_race[(o, d)].append(sn)

    def find(r):
        p = lookup_full.get(full_key(r)) or lookup.get(key(r))
        if p:
            return p
        # source misspelling ('HUFFINESS'): one close surname in the same race
        o, d, sn = key(r)
        close = get_close_matches(sn, by_race.get((o, d), []), n=2, cutoff=0.85)
        if len(close) == 1:
            return lookup[(o, d, close[0])]
        return None

    for f in a.files or allfiles:
        with open(f, newline="") as fh:
            rd = csv.DictReader(fh)
            fields, rows = rd.fieldnames, list(rd)
        cand_rows = [r for r in rows if r["candidate"] not in SKIP and "(W)" not in r["candidate"]
                     and r["office"] not in ("Registered Voters", "Ballots Cast")]
        if not cand_rows or any(r["party"] for r in cand_rows):
            continue  # file already has parties
        filled, missed = 0, set()
        for r in cand_rows:
            p = find(r)
            if p:
                r["party"] = p
                filled += 1
            else:
                missed.add((r["office"], r["candidate"]))
        print(f"{os.path.basename(f)}: filled {filled}/{len(cand_rows)} candidate rows; "
              f"{len(missed)} unmatched candidates (local races)")
        if not a.dry_run and filled:
            with open(f, "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
                w.writeheader()
                w.writerows(rows)


if __name__ == "__main__":
    main()
