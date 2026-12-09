#!/usr/bin/env python3
"""Parse Hart InterCivic 'Canvass Results Report' PDFs (precincts as rows,
choices as columns) for the November 3, 2026 Texas general election.

Each page holds one race (or part of one): the race title at top left, a
header of rotated (vertical) column labels -- candidates ('KEN PAXTON, REP',
'Avery Ayers (W)'), 'Cast Votes', 'Undervotes', 'Overvotes', then per-method
ballots cast, 'Total Ballots Cast', 'Registered Voters', 'Turnout Percentage'
-- and one row per precinct, ending with 'Totals'.

Column labels are rebuilt from the rotated characters grouped by x position;
each value is assigned to the right-most column whose left edge lies left of
the value's right edge. Only race totals per candidate are available; the
ballots-cast-by-method columns give the 'Ballots Cast' breakdown.

Usage:
  uv run python3 python-parsers/parse_2026_general_hart_canvass.py -c COUNTY SOURCE.pdf
"""

import argparse
import os
import re
import sys
from collections import defaultdict

import pdfplumber

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, party_code, to_int, write_rows, check_rows, PARTIES  # noqa: E402
from helpers_2026 import precinct_name  # noqa: E402

NUM_RE = re.compile(r"^-?\d[\d,]*$")
BALLOT_COLS = {
    "absentee voting ballots cast": "absentee",
    "ballot by mail ballots cast": "absentee",
    "early voting ballots cast": "early_voting",
    "election day voting ballots cast": "election_day",
    "election day ballots cast": "election_day",
    "provisional ballots cast": "provisional",
    "total ballots cast": "total",
    "registered voters": "registered",
}


def header_columns(chars):
    cols = defaultdict(list)
    for c in chars:
        if c.get("upright") is False:
            cols[round(c["x0"])].append(c)
    out = []
    for x in sorted(cols):
        cs = sorted(cols[x], key=lambda c: -c["top"])
        text = re.sub(r"\s+", " ", "".join(c["text"] for c in cs)).strip()
        out.append((x, text, min(c["top"] for c in cs), max(c["bottom"] for c in cs)))
    # merge wrapped labels: a second rotated line sits ~9pt right of the first
    merged = []
    for col in out:
        if merged and col[0] - merged[-1][0] <= 15:
            x, t, top, bot = merged[-1]
            merged[-1] = (x, (t + " " + col[1]).strip(), min(top, col[2]), max(bot, col[3]))
            continue
        merged.append(col)
    return merged


def parse(pdf_path, county):
    rows, anomalies = [], []
    stats_by = {}
    with pdfplumber.open(pdf_path) as pdf:
        office = None
        for pno, page in enumerate(pdf.pages, 1):
            cols = header_columns(page.chars)
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            words = [w for w in words if w.get("upright", True)]
            if not cols:
                if "End of report" not in (page.extract_text() or ""):
                    anomalies.append(("no header", f"page {pno}"))
                continue
            head_top = min(c[2] for c in cols)
            head_bottom = max(c[3] for c in cols)
            # race title: upright words between the 'Run Date' line and the rotated header
            rd = [w for w in words if w["text"] == "Date" and w["top"] < head_top]
            title_top = max((w["bottom"] for w in rd), default=0) + 5
            title_words = [w for w in words if title_top < w["top"] < head_top and w["x0"] < 400]
            if title_words:
                lines = defaultdict(list)
                for w in title_words:
                    lines[round(w["top"])].append(w)
                title = " ".join(" ".join(x["text"] for x in sorted(lines[k], key=lambda w: w["x0"]))
                                 for k in sorted(lines))
                office = (title, *normalize_office(title))
            if office is None:
                anomalies.append(("no title", f"page {pno}"))
                continue
            first_col = cols[0][0]
            col_x = [c[0] for c in cols]
            labels = [c[1] for c in cols]
            data_words = [w for w in words if w["top"] > head_bottom]
            lines = defaultdict(list)
            for w in data_words:
                key = round(w["top"])
                # join with an existing line within 2pt
                for k in list(lines):
                    if abs(k - key) <= 2:
                        key = k
                        break
                lines[key].append(w)
            for k in sorted(lines):
                ws = sorted(lines[k], key=lambda w: w["x0"])
                label = " ".join(w["text"] for w in ws if w["x1"] < first_col - 2)
                vals = [w for w in ws if w["x1"] >= first_col - 2]
                if not label or label.lower() in ("precinct",) or label.lower().startswith("totals"):
                    continue
                if not vals:
                    continue
                prec = precinct_name(label)
                cells = {}
                for w in vals:
                    t = w["text"]
                    if t.endswith("%"):
                        continue
                    if not NUM_RE.match(t):
                        anomalies.append(("non-numeric", f"p{pno} {label}: {t}"))
                        continue
                    idx = max((i for i, x in enumerate(col_x) if x < w["x1"] - 3), default=None)
                    if idx is None:
                        anomalies.append(("unplaced", f"p{pno} {label}: {t}"))
                        continue
                    if idx in cells:
                        anomalies.append(("collision", f"p{pno} {label}: {labels[idx]} {cells[idx]} / {t}"))
                    cells[idx] = to_int(t)
                stats = {}
                for i, lab in enumerate(labels):
                    ll = lab.lower()
                    if ll == "turnout percentage":
                        continue
                    if ll in BALLOT_COLS:
                        if i in cells:
                            stats[BALLOT_COLS[ll]] = cells[i]
                        continue
                    if ll == "cast votes" or "write-in votes" in ll:
                        continue
                    if i not in cells:
                        anomalies.append(("missing cell", f"p{pno} {prec} {lab}"))
                        continue
                    if ll == "undervotes":
                        cand, party = "Under Votes", ""
                    elif ll == "overvotes":
                        cand, party = "Over Votes", ""
                    else:
                        m = re.match(r"^(.*?),\s*([A-Z]{3})$", lab)
                        if m and m.group(2) in PARTIES:
                            cand, party = m.group(1).strip(), party_code(m.group(2))
                        else:
                            cand, party = lab, ""
                    rows.append(dict(precinct=prec, office=office[1], district=office[2], party=party,
                                     candidate=cand, votes=cells[i]))
                st = stats_by.setdefault(prec, {})
                for kk, vv in stats.items():
                    st.setdefault(kk, vv)
    for prec, st in stats_by.items():
        if "registered" in st:
            rows.append(dict(precinct=prec, office="Registered Voters", district="",
                             party="", candidate="", votes=st["registered"]))
        if "total" in st:
            bc = dict(precinct=prec, office="Ballots Cast", district="", party="",
                      candidate="", votes=st["total"])
            for f in ("absentee", "early_voting", "election_day", "provisional"):
                if f in st:
                    bc[f] = st[f]
            rows.append(bc)
        else:
            anomalies.append(("no ballots cast", prec))
    return rows, anomalies


def order_rows(rows):
    """Group rows by precinct (stats first), keeping race order of first appearance."""
    precs, by = [], defaultdict(list)
    for r in rows:
        if r["precinct"] not in by:
            precs.append(r["precinct"])
        by[r["precinct"]].append(r)
    out = []
    for p in precs:
        rs = by[p]
        out += [r for r in rs if r["office"] in ("Registered Voters", "Ballots Cast")]
        out += [r for r in rs if r["office"] not in ("Registered Voters", "Ballots Cast")]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--county", required=True)
    ap.add_argument("-o", "--out")
    ap.add_argument("pdf")
    a = ap.parse_args()
    rows, anomalies = parse(a.pdf, a.county)
    rows = order_rows(rows)
    for kind, s in anomalies[:20]:
        print(f"  ANOMALY {kind}: {s[:170]}")
    if len(anomalies) > 20:
        print(f"  ... {len(anomalies)} anomalies total")
    bad = check_rows(rows, a.county)
    path, n = write_rows(a.county, rows, a.out)
    print(f"{a.county}: {n} rows, {len(anomalies)} anomalies, {bad} sum mismatches -> {path}")


if __name__ == "__main__":
    main()
