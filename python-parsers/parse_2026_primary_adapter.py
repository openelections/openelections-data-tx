#!/usr/bin/env python3
"""Parse March 3, 2026 primary reports with the layout parsers written for the
2026 general election.

The general parsers do the page/table work; this wrapper swaps in the primary
file conventions: helpers_2026.normalize_office titles, party taken from the
race title ('REP US Senator', '... - Democratic Party') or --party when the
file covers one party and does not say so, and no Over/Under Votes, Registered
Voters or Ballots Cast rows.

Formats (-f):
  xlsx    Electionware/Clarity 'Table of Contents' workbook, one sheet per race
  canvass Hart 'Canvass Results Report', precincts as rows (PDF)
  custom  Electionware 'Custom Table Report', precincts as rows (PDF)
  ew      Electionware per-precinct report (PDF or --formfeed OCR text)

For large canvass PDFs, --jobs N parses page ranges in N processes.

Usage:
  uv run python3 python-parsers/parse_2026_primary_adapter.py -f FORMAT -c COUNTY -o OUT.csv
        [--party REP] [--jobs 4] SOURCE [SOURCE ...]
"""

import argparse
import importlib
import os
import re
import subprocess
import sys
from multiprocessing import get_context

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers_2026 as H  # noqa: E402

MODULES = {"xlsx": "parse_2026_general_xlsx_ew", "canvass": "parse_2026_general_hart_canvass",
           "custom": "parse_2026_general_custom_table_pdf", "ew": "parse_2026_general_electionware"}
FIELDNAMES = ["county", "precinct", "office", "district", "party", "candidate",
              "votes", "absentee", "early_voting", "election_day", "provisional", "limited"]
SKIP_OFFICE = ("Registered Voters", "Ballots Cast")
SKIP_CAND = ("Over Votes", "Under Votes")
P = {"R": "REP", "D": "DEM"}


TITLE_FIXES = [(r"^(?:Democrat|Republican)\s+(?=Proposition)", ""), (r"\bPropositon\b", "Proposition"),
               (r"^(REP|DEM)\s+\1\s+", r"\1 "), (r"\bUS Rep\b,?", "US Representative,")]


def split_party(title):
    """'Dem - Governor - Democratic Party - Vote for none or one' -> ('Governor', 'DEM')"""
    t = re.sub(r"\s+", " ", title).strip()
    for pat, rep in TITLE_FIXES:
        t = re.sub(pat, rep, t, flags=re.I)
    t = re.sub(r"\s*-?\s*\(?\s*vote for\b.*$", "", t, flags=re.I)
    party = ""
    m = re.search(r"\s*[-–,]?\s*\(?(REPUBLICAN|DEMOCRATIC)(?: PARTY)?\)?\s*$", t, re.I)
    if m:
        party, t = P[m.group(1)[0].upper()], t[:m.start()]
    m = re.match(r"^\(?(REP|DEM|R|D)\)?\s*(?:-\s*|\s)(?=\S)", t, re.I)
    if m:
        party, t = party or P[m.group(1)[0].upper()], t[m.end():]
    return t.strip(" -,"), party


def primary_office(title, *_a, **_k):
    """normalize_office replacement; the party rides along in the office text."""
    t, party = split_party(str(title))
    if re.match(r"^(registered voters|ballots cast)", t, re.I):
        return t, ""
    norm = H.normalize_office(t) or (t, "")
    return f"{party}|{norm[0]}", norm[1]


def gregg_party(title):
    """Gregg's workbook prints no party. Its '#'-numbered propositions are the 13
    Democratic ones, plain numbers the 10 Republican ones. Local single-party races
    were assigned by comparing each race's votes in its precincts with the two
    parties' U.S. Senate votes there; shared races get the party from the canvass
    (finalize_2026_primary.py)."""
    u = title.upper()
    if u.startswith("PROPOSITION"):
        return "DEM" if "#" in u else "REP"
    if re.match(r"(COUNTY COMMISSIONER|JUSTICE OF THE PEACE|COUNTY CONSTABLE) PRECINCT 4\b", u):
        return "DEM"  # 1,991-2,540 votes where DEM/REP Senate votes were 2,562/1,219
    if re.match(r"COUNTY (JUDGE|CLERK|COMM)|JUDGE, COUNTY|DISTRICT CLERK|CRIMINAL DIST|JUSTICE OF THE PEACE|PRECINCT \d+ CHAIR", u):
        return "REP"
    return ""


COUNTY_PARTY = {"GREGG": gregg_party}


def load(fmt):
    mod = importlib.import_module(MODULES[fmt])
    mod.normalize_office = primary_office
    if fmt == "ew":
        mod.DATE_RE = re.compile(r"^\s*[^\w\s]*\s*(?:March|MARCH|Mar)[.\s]*0?3\s*[,.]?\s*2026\b")
    return mod


class _PageRange:
    """Stands in for the pdfplumber module so a parser sees only some pages."""

    def __init__(self, pages):
        self.pages = pages

    def open(self, path):
        import pdfplumber
        return pdfplumber.open(path, pages=self.pages)


def parse_one(args):
    fmt, path, county, pages = args
    mod = load(fmt)
    if county.upper() in COUNTY_PARTY:
        guess = COUNTY_PARTY[county.upper()]

        def with_party(title, *_a, **_k):
            office, district = primary_office(title)
            return (guess(str(title)) + office if office.startswith("|") else office), district
        mod.normalize_office = with_party
    if pages:
        mod.pdfplumber = _PageRange(pages)
    return mod.parse([path] if fmt == "ew" else path, county)[:2]


def page_ranges(path, jobs, step=100):
    if jobs <= 1:
        return [None]
    info = subprocess.run(["pdfinfo", path], capture_output=True, text=True).stdout
    n = int(re.search(r"Pages:\s+(\d+)", info).group(1))
    return [list(range(a, min(n, a + step - 1) + 1)) for a in range(1, n + 1, step)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-f", "--format", required=True, choices=MODULES)
    ap.add_argument("-c", "--county", required=True)
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--party", default="")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("sources", nargs="+")
    a = ap.parse_args()
    rows, anomalies = [], []
    for src in a.sources:
        tasks = [(a.format, src, a.county, pg) for pg in page_ranges(src, a.jobs)]
        if a.jobs > 1:
            # fresh process per page range keeps pdfplumber's memory use flat
            with get_context("spawn").Pool(a.jobs, maxtasksperchild=1) as pool:
                results = []
                for res in pool.imap(parse_one, tasks, chunksize=1):
                    results.append(res)
                    print(f"  {len(results)}/{len(tasks)} page ranges", file=sys.stderr, flush=True)
        else:
            results = [parse_one(t) for t in tasks]
        fp = a.party or next((v for k, v in (("_rep.", "REP"), ("_dem.", "DEM")) if k in src.lower()), "")
        for rs, an in results:
            anomalies += an
            for r in rs:
                if r["office"] in SKIP_OFFICE or r["candidate"] in SKIP_CAND:
                    continue
                party, _, office = r["office"].partition("|")
                if r["candidate"] in ("Write-ins",) and not int(r["votes"]):
                    continue
                rows.append({**r, "office": office, "party": party or r["party"] or fp,
                             "candidate": H.clean_candidate(r["candidate"])})
    seen, dups, bad = set(), 0, 0
    for r in rows:
        k = (r["precinct"], r["office"], r["district"], r["party"], r["candidate"])
        dups += k in seen
        seen.add(k)
        ms = [int(r[m]) for m in FIELDNAMES[7:] if r.get(m) not in (None, "")]
        bad += bool(ms) and sum(ms) != int(r["votes"])
    H.write_county_csv(a.out, a.county.title(), rows, FIELDNAMES)
    for s in anomalies[:12]:
        print("  ANOMALY", str(s)[:200])
    print(f"{a.county}: {len(rows)} rows, {len(anomalies)} anomalies, {dups} dups, {bad} sum mismatches, "
          f"{sum(not r['party'] for r in rows)} without party -> {a.out}")


if __name__ == "__main__":
    main()
