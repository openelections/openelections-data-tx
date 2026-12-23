#!/usr/bin/env python3
"""Align a parsed March 3, 2026 primary precinct CSV with the SOS county canvass
(2026/20260303__tx__primary__county.csv) and report every remaining difference.

Only this county's own canvass rows are used:
  * candidate names in a race are set to the canvass spelling (title-cased, as in
    the counties already published) when the words match;
  * a race the canvass does not list, whose candidates all appear in one canvass
    race of the same party, takes that race's title ('... - Unexpired Term',
    titles merged by the page layout);
  * rows without a party take it from the canvass race their candidates belong to.
Votes are never changed.

Usage:
  uv run python3 python-parsers/finalize_2026_primary.py IN.csv [IN.csv ...] [--write DIR] [-v]
"""

import argparse
import csv
import os
import re
import sys
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers_2026 import load_county_baseline  # noqa: E402

SUFFIX = {"JR", "SR", "II", "III", "IV"}
LOCAL = re.compile(r"^(County|Precinct|Justice Of The Peace|Prop|Judge County|District (And )?County|Constable|"
                   r"District Clerk|Criminal District|District Judge|Referend|Sheriff|Judge Probate)", re.I)


def words(name):
    n = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().upper()
    n = re.sub(r"[\"'`]", "", n)
    return [w for w in re.findall(r"[A-Z]+", n) if w not in SUFFIX]


def same(a, b):
    """Same person: equal words, one name inside the other, or a near-identical spelling."""
    x, y = words(a), words(b)
    if not x or not y:
        return False
    if sorted(x) == sorted(y) or "".join(x) == "".join(y):
        return True
    sx, sy = set(x), set(y)
    if len(sx & sy) >= 2 and (sx <= sy or sy <= sx):
        return True
    return SequenceMatcher(None, " ".join(sorted(x)), " ".join(sorted(y))).ratio() >= 0.88


# local races whose party the source does not print, settled by hand
PARTY_FIX = {("Gregg", "County Chair", "PHIL BURNS SR"): "DEM", ("Gregg", "County Chair", "WILLIAM MCWHORTER"): "REP"}


def process(path, base_all, outdir, verbose):
    with open(path, newline="") as fh:
        rd = csv.DictReader(fh)
        fields, rows = rd.fieldnames, list(rd)
    if not rows:
        print(f"{path}: EMPTY")
        return
    county = rows[0]["county"]
    for r in rows:
        r["party"] = r["party"] or PARTY_FIX.get((county, r["office"], r["candidate"]), "")
    base = defaultdict(dict)  # (office, district, party) -> {cand: votes}
    for (c, o, d, p, cand), v in base_all.items():
        if c == county.upper():
            base[(o, d, p)][cand] = v
    races = defaultdict(set)
    for r in rows:
        races[(r["office"], r["district"], r["party"])].add(r["candidate"])
    ren = {}
    for k, cands in races.items():
        real = [c for c in cands if c.lower() != "write-ins"]
        target = k if k in base else None
        if not target:
            hits = [b for b in base if k[2] in ("", b[2]) and real and
                    all(any(same(c, n) for n in base[b]) for c in real)]
            target = hits[0] if len(hits) == 1 else None
        for c in cands:
            if target:
                m = [n for n in base[target] if same(c, n)]
                if len(m) > 1:
                    m = [n for n in m if sorted(words(n)) == sorted(words(c))]
                ren[k + (c,)] = target + (m[0].title() if len(m) == 1 else c,)
                if not m and k[2]:  # in this race only because the page layout merged two titles
                    votes = sum(int(r["votes"]) for r in rows if
                                (r["office"], r["district"], r["party"], r["candidate"]) == k + (c,))
                    hits = [(b, n) for b in base for n in base[b]
                            if b[2] == k[2] and same(c, n) and base[b][n] == votes]
                    if len(hits) == 1:
                        ren[k + (c,)] = hits[0][0] + (hits[0][1].title(),)
            else:
                # merged titles: place each candidate on its own
                hits = {(b, n) for b in base for n in base[b] if k[2] in ("", b[2]) and same(c, n)}
                if len(hits) == 1 and not LOCAL.match(k[0]):
                    b, n = next(iter(hits))
                    ren[k + (c,)] = b + (n.title(),)
                else:
                    ren[k + (c,)] = k + (c,)
    sums, changed = defaultdict(int), 0
    for r in rows:
        k = (r["office"], r["district"], r["party"], r["candidate"])
        n = ren[k]
        changed += n[:3] != k[:3]
        r["office"], r["district"], r["party"], r["candidate"] = n
        sums[n] += int(r["votes"])
    ok, diffs = 0, []
    for b, cands in base.items():
        for n, v in cands.items():
            got = sums.get(b + (n.title(),))
            if got == v:
                ok += 1
            elif got is not None or v:
                diffs.append((b, n, v, got))
    extra = sorted(k for k in sums if k[:3] not in base and not LOCAL.match(k[0]) or
                   (k[:3] in base and k[3].upper() not in base[k[:3]]
                    and k[3] not in {n.title() for n in base[k[:3]]}))
    keys = defaultdict(int)
    bad = 0
    for r in rows:
        keys[(r["precinct"], r["office"], r["district"], r["party"], r["candidate"])] += 1
        ms = [int(r[m]) for m in fields[7:] if r[m] not in ("", None)]
        bad += bool(ms) and sum(ms) != int(r["votes"])
    dups = [k for k, n in keys.items() if n > 1]
    print(f"{county}: {len(rows)} rows, {len({r['precinct'] for r in rows})} precincts, {ok} canvass totals match, "
          f"{len(diffs)} differ, {len(extra)} not in canvass, {len(dups)} dups, {bad} sum mismatches, "
          f"{sum(not r['party'] for r in rows)} without party, {changed} rows re-titled")
    lim = None if verbose else 8
    for b, n, v, got in diffs[:lim]:
        print(f"   DIFF {b} {n}: canvass {v}, precincts {got}")
    for k in extra[:lim]:
        print(f"   EXTRA {k}: {sums[k]}")
    for k in dups[:3]:
        print(f"   DUP {k}")
    if outdir:
        slug = county.lower().replace(" ", "_")
        drop = [f for f in fields[7:] if not any(r[f] not in ("", None) for r in rows)]
        fields = [f for f in fields if f not in drop]
        with open(os.path.join(outdir, f"20260303__tx__primary__{slug}__precinct.csv"), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--write", metavar="DIR")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    base = load_county_baseline()
    for f in a.files:
        process(f, base, a.write, a.verbose)


if __name__ == "__main__":
    main()
