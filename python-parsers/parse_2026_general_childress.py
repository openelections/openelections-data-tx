#!/usr/bin/env python3
"""Parse the Childress County hand-entry workbook for the November 3, 2026
Texas general election (one tab per precinct/ballot style: 101, 201, 301,
401 CISD).

Each tab lists races as a title row followed by '<Candidate> (<PARTY>)' rows
with Early Voting, Election Day, Ballot by Mail and TOTAL columns, ending with
'Total Votes Cast'. The workbook is an unofficial manual worksheet: blank cells
mean 'unknown' and are left empty. 'Write-in' rows with no counts are skipped.
One title cell holds a stray number instead of the office; titles are recovered
from the County Summary tab by the race's first candidate.

Note: the '401 County' ballot style has no tab in the source workbook.

Usage:
  uv run python3 python-parsers/parse_2026_general_childress.py SOURCE.xlsx
"""

import os
import re
import sys
import warnings

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, party_code, write_rows, check_rows  # noqa: E402

warnings.filterwarnings("ignore")
CAND_RE = re.compile(r"^(.*?)\s*\((REP|DEM|LIB|GRN|IND)\)\s*$")
COLS = {"Early Voting": "early_voting", "Election Day": "election_day",
        "Ballot by Mail": "absentee", "TOTAL": "votes"}


def summary_order(ws):
    """Race titles in County Summary order."""
    out = []
    for r in ws.iter_rows(values_only=True):
        v = r[0]
        if (isinstance(v, str) and not any(isinstance(x, (int, float)) for x in r[1:])
                and v.upper() not in ("FOR", "AGAINST") and not CAND_RE.match(v)
                and v.strip() not in ("Write-in", "Total Votes Cast")
                and not v.startswith(("CHILDRESS", "November", "Office /"))):
            out.append(v.strip())
    return out


def summary_titles(ws):
    """first candidate -> race title, from the County Summary tab."""
    out, title, first = {}, None, True
    for r in ws.iter_rows(values_only=True):
        v = r[0]
        if not isinstance(v, str):
            continue
        if any(isinstance(x, (int, float)) for x in r[1:]) or v.upper() in ("FOR", "AGAINST") or CAND_RE.match(v):
            if title and first:
                out[v.strip()] = title
                first = False
        elif v.strip() not in ("Write-in", "Total Votes Cast"):
            title, first = v.strip(), True
    return out


def main():
    path = sys.argv[1]
    wb = openpyxl.load_workbook(path, data_only=True)
    order = summary_order(wb["County Summary"])
    rows = []
    for ws in wb.worksheets:
        if not re.match(r"^\d{3}", ws.title):
            continue
        prec = ws.title.strip()
        data = list(ws.iter_rows(values_only=True))
        hdr = None
        title = None
        prev_title = None
        pending_numeric_title = False
        for r in data:
            v = r[0]
            if v == "Office / Candidate / Proposition":
                hdr = {i: COLS[h] for i, h in enumerate(r) if h in COLS}
                continue
            if hdr is None or v is None:
                continue
            nums = [r[i] for i in hdr]
            is_choice = isinstance(v, str) and (CAND_RE.match(v) or v.strip().upper() in ("FOR", "AGAINST"))
            nums = [None if (x is None or str(x).strip() == "") else x for x in nums]
            if isinstance(v, str) and v.strip() == "Total Votes Cast":
                continue
            if isinstance(v, str) and v.strip() == "Write-in":
                if all(x is None for x in nums):
                    continue
                is_choice = True
                v = "Write-ins"
            if not is_choice:
                if isinstance(v, str):
                    title, pending_numeric_title = v.strip(), False
                    prev_title = title
                else:
                    # stray number in the title cell: take the race that follows
                    # the previous one in the County Summary
                    nxt = order.index(prev_title) + 1 if prev_title in order else None
                    title = order[nxt] if nxt is not None and nxt < len(order) else None
                    print(f"  NOTE {prec}: title cell {v!r} -> {title!r}")
                    prev_title = title
                    if title is None:
                        pending_numeric_title = True
                continue
            name = v.strip()
            if title is None and not pending_numeric_title:
                continue
            if pending_numeric_title:
                title = titles.get(name)
                pending_numeric_title = False
                if title is None:
                    print(f"  WARNING no title for {prec}: {name}")
                    continue
            m = CAND_RE.match(name)
            party, cand = (party_code(m.group(2)), m.group(1).strip()) if m else ("", name)
            office, district = normalize_office(title)
            rec = dict(precinct=prec, office=office, district=district, party=party, candidate=cand)
            for i, f in hdr.items():
                rec[f] = "" if r[i] is None or str(r[i]).strip() == "" else int(r[i])
            if rec["votes"] == "" and all(rec[f] != "" for f in ("early_voting", "election_day", "absentee")):
                # TOTAL formula cell is blank in the source; method counts are complete
                rec["votes"] = rec["early_voting"] + rec["election_day"] + rec["absentee"]
            rows.append(rec)
    bad = check_rows(rows, "Childress")
    out, n = write_rows("Childress", rows)
    print(f"Childress: {n} rows, {bad} sum mismatches -> {out}")


if __name__ == "__main__":
    main()
