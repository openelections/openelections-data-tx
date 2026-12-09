#!/usr/bin/env python3
"""Compare 2026 general precinct files with the county-level canvass file.

For each county that has a precinct file, sum the precinct votes by race and
candidate and compare against 2026/20261103__tx__general__county.csv (the SOS
County by County Canvass). Only races that appear in the canvass are checked
(local races have no canvass row). Candidates are matched by office, district
and name; write-in candidates are compared only when a precinct row carries the
same name.

Usage (from the repo root):
    uv run python3 python-parsers/compare_2026_general_county.py [county ...] [-o out.csv]

Prints a per-county summary and writes every difference to the output CSV
(default: 2026/20261103__precinct_vs_county_diffs.csv is NOT written unless -o is given).
"""
import csv
import glob
import os
import re
import sys
import unicodedata
from collections import defaultdict

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)
COUNTY_FILE = os.path.join(ROOT, "2026", "20261103__tx__general__county.csv")
PRECINCT_GLOB = os.path.join(ROOT, "2026", "counties", "20261103__tx__general__*__precinct.csv")
SKIP_OFFICES = {"ballots cast", "registered voters", "over votes", "under votes"}


def office_key(office):
    o = office.lower()
    o = re.sub(r"\bno\.?\s*(?=\d)", "", o)
    o = re.sub(r"[^a-z0-9 ]", " ", o)
    o = re.sub(r"\b(\d+)(st|nd|rd|th)\b", r"\1", o)
    o = re.sub(r"\bcourt of appeals district\b", "court of appeals", o)
    o = re.sub(r"\bjudicial district\b", "judicial", o)
    o = re.sub(r"\bplace\b", "", o)
    o = re.sub(r"\bunexpired( term)?\b", "unexpired", o)
    return " ".join(o.split())


def split_office(office, district):
    """Fold the district (e.g. 'Place 7') into the key for offices that carry it separately."""
    d = "" if district in ("", "NA") else district
    return office_key(office + " " + d)


def name_words(name):
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    n = re.sub(r"\(.*?\)", " ", name.upper())
    n = n.replace('"', "").replace("'", "")
    return [w for w in re.findall(r"[A-Z]+", n) if w not in ("JR", "SR", "II", "III", "IV")]


def is_writein(name):
    return "(W)" in name.upper() or "WRITE" in name.upper()


def cand_key(name):
    w = name_words(name)
    return w[-1] if w else ""


def read_county_file():
    base = defaultdict(lambda: defaultdict(list))  # county -> race -> [(cand, party, votes)]
    for r in csv.DictReader(open(COUNTY_FILE)):
        base[r["county"]][split_office(r["office"], r["district"])].append(
            (r["candidate"], r["party"], int(r["votes"])))
    return base


def read_precinct_file(path):
    races = defaultdict(lambda: defaultdict(lambda: [0, "", 0]))  # race -> cand -> [votes, party, rows]
    names = {}
    with open(path) as fh:
        for r in csv.DictReader(fh):
            if r["office"].lower() in SKIP_OFFICES or r["votes"] == "":
                continue
            if r["candidate"].lower() in ("over votes", "under votes", "write-ins", "write-in",
                                          "unassigned write-ins", "total", "total votes cast"):
                continue
            race = split_office(r["office"], r["district"])
            e = races[race][r["candidate"].upper()]
            e[0] += int(r["votes"])
            e[1] = e[1] or r["party"]
            e[2] += 1
            names[(race, r["candidate"].upper())] = r["candidate"]
    return races


def compare_county(county, canvass, races, diffs):
    checked = ok = 0
    for race, cands in canvass.items():
        if race not in races:
            continue
        precinct = races[race]
        by_surname = defaultdict(list)
        for pname in precinct:
            by_surname[cand_key(pname)].append(pname)
        used = set()
        for cname, party, votes in cands:
            matches = [p for p in by_surname.get(cand_key(cname), []) if p not in used]
            if len(matches) > 1:  # several candidates share a surname: use full word overlap
                cw = set(name_words(cname))
                matches.sort(key=lambda p: -len(cw & set(name_words(p))))
            if not matches:
                if not is_writein(cname) and not (votes == 0):
                    diffs.append((county, race, cname, votes, "", "candidate missing from precinct file"))
                    checked += 1
                continue
            p = matches[0]
            used.add(p)
            checked += 1
            if precinct[p][0] == votes:
                ok += 1
            else:
                diffs.append((county, race, cname, votes, precinct[p][0],
                              f"precinct - county = {precinct[p][0] - votes:+d}"))
        for pname, (v, _, _) in precinct.items():
            if pname not in used and not is_writein(pname) and v:
                diffs.append((county, race, "", "", v, f"precinct candidate not in canvass: {pname}"))
    return checked, ok


def main():
    args = sys.argv[1:]
    out = None
    if "-o" in args:
        i = args.index("-o")
        out = args[i + 1]
        del args[i:i + 2]
    wanted = {a.lower().replace(" ", "_") for a in args}
    base = read_county_file()
    total_checked = total_ok = 0
    bad_counties = []
    all_diffs = []
    files = sorted(glob.glob(PRECINCT_GLOB))
    for path in files:
        slug = os.path.basename(path).split("__")[3]
        if wanted and slug not in wanted:
            continue
        with open(path) as fh:
            county = next(csv.DictReader(fh))["county"]
        if county not in base:
            print(f"{county}: not in canvass file")
            continue
        diffs = []
        checked, ok = compare_county(county, base[county], read_precinct_file(path), diffs)
        total_checked += checked
        total_ok += ok
        all_diffs += diffs
        if diffs:
            bad_counties.append((county, len(diffs), checked))
    print(f"{len(files)} precinct files; {total_checked} candidate totals compared, "
          f"{total_ok} match ({100 * total_ok / max(total_checked, 1):.1f}%)")
    print(f"{len(bad_counties)} counties with differences:")
    for c, n, ch in sorted(bad_counties, key=lambda x: -x[1]):
        print(f"  {c:16s} {n:4d} differing of {ch}")
    if out:
        with open(out, "w", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(["county", "race", "candidate", "county_votes", "precinct_votes", "note"])
            w.writerows(all_diffs)
        print(f"wrote {len(all_diffs)} differences to {out}")


if __name__ == "__main__":
    main()
