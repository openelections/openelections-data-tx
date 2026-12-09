#!/usr/bin/env python3
"""Parse the Collingsworth County results workbook for the November 3, 2026
Texas general election.

One table: Candidate | Office (only on a race's first row) | Tot ABBM | ABBM-<pct>
... | Tot EV | P<pct>-EV ... | Tot ED | P<pct>-ED ... | Tot Votes. Precinct
values are taken from the per-precinct columns (ABBM -> absentee, EV ->
early_voting, ED -> election_day); votes is their sum. The workbook's 'Tot'
columns are not used (some are hand-entered and disagree with their parts).
'P1-EV' is precinct 101 and 'P3402-ED' is precinct 402. The workbook has no
party labels.

Usage:
  uv run python3 python-parsers/parse_2026_general_collingsworth.py SOURCE.xlsx
"""

import os
import re
import sys
import warnings

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows, check_rows  # noqa: E402

warnings.filterwarnings("ignore")
FIX = {"1": "101", "3402": "402"}


ABBREV = [
    (r"^Atty General$", "Attorney General"),
    (r"^Comm Gen Land$", "Commissioner of the General Land Office"),
    (r"^Comm of Ag$", "Commissioner of Agriculture"),
    (r"^Comp-Pub Accts$", "Comptroller of Public Accounts"),
    (r"^RR Comm$", "Railroad Commissioner"),
    (r"^Chief Just, Sup Crt$", "Chief Justice, Supreme Court"),
    (r"^Just, SC, PL ?2$", "Justice, Supreme Court, Place 2, Unexpired Term"),
    (r"^Just, SC, PL ?(\d+)$", r"Justice, Supreme Court, Place \1"),
    (r"^Jud, COCA, PL ?(\d+)$", r"Judge, Court of Criminal Appeals, Place \1"),
    (r"^Chief Just, ?15 COAPD$", "Chief Justice, 15th Court of Appeals District"),
    (r"^Chief Just, ?7th COAD$", "Chief Justice, 7th Court of Appeals District"),
    (r"^Just, 15th COAD, PL ?(\d+)$", r"Justice, 15th Court of Appeals District, Place \1"),
    (r"^Just\., 7th COAD, PL ?2$", "Justice, 7th Court of Appeals District, Place 2, Unexpired Term"),
    (r"^St House, Rep Dist (\d+)$", r"State Representative, District \1"),
    (r"^St Sen, Dist (\d+)$", r"State Senator, District \1"),
    (r"^County Comm\.? Pct (\d+)$", r"County Commissioner, Precinct \1"),
    (r"^Justice of Peace$", "Justice of the Peace"),
]


def expand(title):
    for pat, rep in ABBREV:
        if re.match(pat, title):
            return re.sub(pat, rep, title)
    return title


def colmap(hdr):
    out = {}
    for j, h in enumerate(hdr):
        if not isinstance(h, str):
            continue
        h = h.replace(" ", "")
        m = re.match(r"^ABBM-?(\d+)$", h)
        if m:
            out[j] = ("absentee", m.group(1))
            continue
        m = re.match(r"^P(\d+)-(EV|ED)$", h)
        if m:
            out[j] = ("early_voting" if m.group(2) == "EV" else "election_day", m.group(1))
    return {j: (f, FIX.get(p, p)) for j, (f, p) in out.items()}


def main():
    wb = openpyxl.load_workbook(sys.argv[1], data_only=True)
    data = list(wb.worksheets[0].iter_rows(values_only=True))
    cols = colmap(data[1])
    precincts = sorted({p for _, p in cols.values()})
    title = None
    by = {}
    for r in data[2:]:
        name = r[0]
        if not isinstance(name, str) or name.strip().upper().startswith("TOTAL"):
            continue
        if r[4]:
            title = str(r[4]).strip()
        office, district = normalize_office(expand(title))
        cand = re.sub(r"\s*/\s*Write-In$", " (W)", name.strip(), flags=re.I)
        for p in precincts:
            rec = dict(precinct=p, office=office, district=district, party="", candidate=cand)
            for j, (f, pp) in cols.items():
                if pp == p:
                    rec[f] = int(r[j] or 0)
            rec["votes"] = rec.get("absentee", 0) + rec.get("early_voting", 0) + rec.get("election_day", 0)
            by.setdefault(p, []).append(rec)
    # drop races with no votes at all in a precinct (race not on that ballot)
    rows = []
    for p in precincts:
        tot = {}
        for r in by[p]:
            tot[(r["office"], r["district"])] = tot.get((r["office"], r["district"]), 0) + r["votes"]
        rows += [r for r in by[p] if tot[(r["office"], r["district"])] > 0]
    bad = check_rows(rows, "Collingsworth")
    out, n = write_rows("Collingsworth", rows)
    print(f"Collingsworth: {n} rows, {bad} sum mismatches -> {out}")


if __name__ == "__main__":
    main()
