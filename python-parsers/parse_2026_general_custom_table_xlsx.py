#!/usr/bin/env python3
"""Parse Electionware 'Custom Table Report' Excel exports (Ellis County) for the
November 3, 2026 Texas general election.

The sheet is a sequence of tables. A STATISTICS table: a header row naming
'Registered Voters - Total', 'Ballots Cast - Total', ... then precinct rows.
Each race table: a title row, a 'VOTE FOR N' row, a header row of choice names
('REP Ken Paxton', 'Write-in Totals', 'Write-in: ...', 'Total Votes Cast',
'Overvotes', 'Undervotes', 'Contest Total'), precinct rows and a 'Totals' row.
Tables may continue (title/header repeated) after a page break.

Write-ins are reported as one 'Write-ins' row ('Write-in Totals'); individual
write-in columns are skipped.

Usage:
  uv run python3 python-parsers/parse_2026_general_custom_table_xlsx.py -c COUNTY SOURCE.xlsx
"""

import argparse
import os
import re
import sys
import warnings

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, party_code, to_int, write_rows, check_rows  # noqa: E402
from helpers_2026 import precinct_name  # noqa: E402

warnings.filterwarnings("ignore")
PARTY_RE = re.compile(r"^(REP|DEM|LIB|GRN|IND)\s+(.+)$")
NUMLIKE = re.compile(r"^-?[\d,]+$")


def choice(name):
    """Header cell -> (party, candidate) or None to skip."""
    n = re.sub(r"\s+", " ", str(name)).strip()
    low = n.lower()
    if low.startswith("write-in totals"):
        return "", "Write-ins"
    if low.startswith("write-in:") or low in ("total votes cast", "contest total", "contest totals"):
        return None
    if low == "overvotes":
        return "", "Over Votes"
    if low == "undervotes":
        return "", "Under Votes"
    m = PARTY_RE.match(n)
    if m:
        return party_code(m.group(1)), m.group(2).strip()
    return "", n


def parse(path, county):
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    data = [list(r) for r in ws.iter_rows(values_only=True)]
    rows, stats, anomalies = [], {}, []
    office, header, mode = None, None, None
    for i, r in enumerate(data):
        vals = [(j, v) for j, v in enumerate(r) if v not in (None, "")]
        if not vals:
            continue
        texts = [str(v).strip() for _, v in vals]
        nxt = [str(v).strip() for v in (data[i + 1] if i + 1 < len(data) else []) if v not in (None, "")]
        if nxt and re.match(r"^VOTE FOR \d+", nxt[0], re.I) and not re.match(r"^VOTE FOR", texts[0], re.I):
            offices = [normalize_office(t) for t in texts]
            mode = "race"
            header = None
            continue
        if texts[0] == "STATISTICS":
            mode, header = "stats", None
            continue
        if re.match(r"^VOTE FOR \d+", texts[0], re.I):
            continue
        is_data = len(vals) >= 2 and all(NUMLIKE.match(t) or t.endswith("%") for t in texts[1:])
        if not is_data:
            header = {j: v for j, v in vals}
            if mode == "race":
                # split side-by-side races at their 'Contest Total' columns
                groups, cur = [], {}
                for j, v in vals:
                    cur[j] = v
                    if str(v).strip().lower().startswith("contest total"):
                        groups.append(cur)
                        cur = {}
                if cur:
                    groups.append(cur)
                if len(groups) != len(offices):
                    anomalies.append(("race split", f"row {i + 1}: {len(groups)} groups, {len(offices)} titles"))
                race_of = {}
                for g, off in zip(groups, offices):
                    for j in g:
                        race_of[j] = off
            continue
        label = texts[0]
        if label.lower().startswith("total") or header is None:
            continue
        p = precinct_name(label)
        cells = {j: v for j, v in vals[1:]}
        if mode == "stats":
            for j, v in cells.items():
                h = str(header.get(j, "")).lower()
                if h.startswith("registered voters"):
                    stats.setdefault(p, {})["reg"] = to_int(v)
                elif h.startswith("ballots cast - total"):
                    stats.setdefault(p, {})["bc"] = to_int(v)
            continue
        for j, h in header.items():
            c = choice(h)
            if c is None:
                continue
            if j not in cells:
                if race_of.get(j) is None or not any(
                        k in cells for k, o in race_of.items() if o == race_of.get(j)):
                    continue
                anomalies.append(("missing cell", f"row {i + 1} {label} {h}"))
                continue
            office = race_of.get(j)
            if office is None:
                continue
            rows.append(dict(precinct=p, office=office[0], district=office[1], party=c[0],
                             candidate=c[1], votes=to_int(cells[j])))
    out = []
    seen = set()
    for r in rows:
        p = r["precinct"]
        if p not in seen:
            seen.add(p)
            st = stats.get(p, {})
            if "reg" in st:
                out.append(dict(precinct=p, office="Registered Voters", district="", party="",
                                candidate="", votes=st["reg"]))
            if "bc" in st:
                out.append(dict(precinct=p, office="Ballots Cast", district="", party="",
                                candidate="", votes=st["bc"]))
    # regroup by precinct
    by = {}
    for r in out + rows:
        by.setdefault(r["precinct"], []).append(r)
    return [r for p in by for r in by[p]], anomalies


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--county", required=True)
    ap.add_argument("-o", "--out")
    ap.add_argument("xlsx")
    a = ap.parse_args()
    rows, anomalies = parse(a.xlsx, a.county)
    for kind, s in anomalies[:20]:
        print(f"  ANOMALY {kind}: {s[:170]}")
    bad = check_rows(rows, a.county)
    path, n = write_rows(a.county, rows, a.out)
    print(f"{a.county}: {n} rows, {len(anomalies)} anomalies, {bad} sum mismatches -> {path}")


if __name__ == "__main__":
    main()
