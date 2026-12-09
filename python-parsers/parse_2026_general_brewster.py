#!/usr/bin/env python3
"""Parse the Brewster County canvass PDF for the November 3, 2026 Texas general
election.

Each page holds three tables (EARLY VOTING, ELECTION DAY, TOTAL) with
precincts as rows and choices as columns: PRECINCT | REGISTERED | VOTED |
% VOTED | <choice columns>. Above the choice columns are the office titles
(wrapped, each centered over its group of columns), then a first-name line
and a last-name line ('ABBOTT (REP)').

Parsed by word coordinates: value columns come from the data rows' number
positions; the two lines above 'PRECINCT' give each column's name; office
titles are clustered by x-range and assigned to the columns beneath them.
Early voting and election day become early_voting / election_day; votes is
taken from the TOTAL table.

Usage:
  uv run python3 python-parsers/parse_2026_general_brewster.py SOURCE.pdf
"""

import re
import os
import sys
from collections import defaultdict

import pdfplumber

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows, check_rows  # noqa: E402

# columns whose centered group title is ambiguous by position
OVERRIDE = {"ARTHUR DIBIANCA (LIB)": "RAILROAD COMMISSIONER"}
PARTY_RE = re.compile(r"^(.*?)\s*\((REP|DEM|LIB|GRN)\)?$")


def lines_of(words, tol=2.5):
    ls = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if ls and abs(ls[-1][0] - w["top"]) <= tol:
            ls[-1][1].append(w)
        else:
            ls.append([w["top"], [w]])
    return [(t, sorted(ws, key=lambda w: w["x0"])) for t, ws in ls]


def clusters(ws, gap=12):
    out = []
    for w in sorted(ws, key=lambda w: w["x0"]):
        if out and w["x0"] - out[-1]["x1"] <= gap:
            out[-1]["text"] += " " + w["text"]
            out[-1]["x1"] = w["x1"]
        else:
            out.append(dict(text=w["text"], x0=w["x0"], x1=w["x1"]))
    return out


def parse(path):
    tables = defaultdict(dict)  # method -> {(office, cand): {precinct: n}}
    stats = {}
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            words = page.extract_words()
            L = lines_of(words)
            page_titles = {}
            hdr_idx = [i for i, (t, ws) in enumerate(L) if ws[0]["text"] == "PRECINCT"]
            for n, hi in enumerate(hdr_idx):
                top_ws = L[hi][1]
                pv = next(w for w in top_ws if w["text"] == "VOTED" and w["x0"] > 150)
                start_x = pv["x1"] + 30  # past '% VOTED'
                pct = next((w for w in top_ws if w["text"] == "%"), None)
                if pct:
                    start_x = max(w["x1"] for w in top_ws if w["text"] == "VOTED") + 2
                # header block: lines above until the previous table's end
                prev_end = 0 if n == 0 else hdr_idx[n - 1]
                hdr_lines = []
                for j in range(hi - 1, prev_end, -1):
                    t, ws = L[j]
                    f0 = ws[0]["text"]
                    if f0 in ("EV", "ED", "Provisional", "Canvassed", "Brewster", "CANVASS", "GENERAL") or \
                            (f0 == "TOTAL" and any(re.fullmatch(r"\d+", w["text"]) for w in ws)) or \
                            ws[0]["top"] < 60:
                        break
                    hdr_lines.insert(0, (t, ws))
                method_words = " ".join(w["text"] for t, ws in hdr_lines for w in ws if w["x0"] < 160)
                method = ("early_voting" if "EARLY" in method_words else
                          "election_day" if "ELECTION" in method_words else "votes")
                # data rows
                data = []
                for j in range(hi + 1, len(L)):
                    t, ws = L[j]
                    lab = ws[0]["text"]
                    if lab in ("EV", "ED", "TOTAL", "Provisional", "PRECINCT") or not re.fullmatch(r"\d+", lab):
                        break
                    data.append(ws)
                if not data:
                    continue
                # value columns from data numbers right of start_x
                xs = sorted({round(w["x1"]) for ws in data for w in ws if w["x0"] > start_x - 5})
                cols = []
                for x in xs:
                    if cols and x - cols[-1][-1] <= 12:
                        cols[-1].append(x)
                    else:
                        cols.append([x])
                col_x1 = [max(c) for c in cols]
                # names: last-name line (PRECINCT line) and first-name line above it
                def assign(ws):
                    out = defaultdict(list)
                    for w in ws:
                        if w["x0"] < start_x - 25:
                            continue
                        cx = (w["x0"] + w["x1"]) / 2
                        k = min(range(len(col_x1)), key=lambda i: abs(col_x1[i] - 15 - cx))
                        out[k].append(w["text"])
                    return out
                # last names: split the PRECINCT line text at party markers
                lw = [w for w in top_ws if w["x0"] > start_x - 25]
                parts, cur = [], []
                for w in lw:
                    cur.append(w)
                    if re.search(r"\((REP|DEM|LIB|GRN|IND)\)?$", w["text"]) or w["text"] in ("TOTALS", "FOR", "AGAINST"):
                        parts.append(cur)
                        cur = []
                if cur:
                    parts.append(cur)
                if len(parts) == len(col_x1):
                    last = {k: [w["text"] for w in ws] for k, ws in enumerate(parts)}
                else:
                    last = assign(lw)
                fl = [c for c in clusters([w for w in hdr_lines[-1][1] if w["x0"] > start_x - 25], gap=8)] if hdr_lines else []
                first = defaultdict(list)
                for c in fl:
                    cx = (c["x0"] + c["x1"]) / 2
                    k = min(range(len(col_x1)), key=lambda i: abs(col_x1[i] - 15 - cx))
                    first[k].append(c["text"])
                office_ws = [w for t, ws in hdr_lines[:-1] for w in ws if w["x0"] > start_x - 40]
                # office titles: cluster each line, then merge clusters across lines by x-overlap
                titles = []
                for t, ws in hdr_lines[:-1]:
                    for c in clusters([w for w in ws if w["x0"] > start_x - 40], gap=14):
                        for tt in titles:
                            if c["x0"] < tt["x1"] + 5 and c["x1"] > tt["x0"] - 5:
                                tt["text"] += " " + c["text"]
                                tt["x0"], tt["x1"] = min(tt["x0"], c["x0"]), max(tt["x1"], c["x1"])
                                break
                        else:
                            titles.append(dict(c))
                for k, x1 in enumerate(col_x1):
                    cx = x1 - 15
                    name = " ".join(first.get(k, []) + last.get(k, []))
                    if titles:
                        tt = min(titles, key=lambda t: 0 if t["x0"] - 20 <= cx <= t["x1"] + 20
                                 else min(abs(cx - t["x0"]), abs(cx - t["x1"])) + 20)
                        title = tt["text"]
                        page_titles[k] = title
                    else:
                        title = page_titles.get(k, "UNKNOWN")
                    key = (title, name)
                    for ws in data:
                        prec = ws[0]["text"]
                        vals = [w for w in ws if w["x0"] > start_x - 5]
                        hit = [w for w in vals if abs(round(w["x1"]) - x1) <= 12]
                        if hit:
                            tables[method].setdefault(key, {})[prec] = int(hit[0]["text"].replace(",", ""))
                if method == "votes":
                    for ws in data:
                        nums = [w["text"] for w in ws]
                        stats[ws[0]["text"]] = (int(nums[1]), int(nums[2]))
    return tables, stats


def main():
    tables, stats = parse(sys.argv[1])
    rows = []
    precincts = sorted(stats, key=int)
    keys = list(tables["votes"].keys())
    for p in precincts:
        rows.append(dict(precinct=p, office="Registered Voters", district="", party="", candidate="",
                         votes=stats[p][0]))
        rows.append(dict(precinct=p, office="Ballots Cast", district="", party="", candidate="",
                         votes=stats[p][1]))
        for key in keys:
            if p not in tables["votes"][key]:
                continue
            title, name = key
            title = OVERRIDE.get(name, title)
            office, district = normalize_office(title)
            m = PARTY_RE.match(name)
            party, cand = (m.group(2), m.group(1).strip()) if m else ("", name)
            if cand.upper() == "WRITE-IN TOTALS":
                cand = "Write-ins"
            rec = dict(precinct=p, office=office, district=district, party=party, candidate=cand,
                       votes=tables["votes"][key][p])
            for meth in ("early_voting", "election_day"):
                v = tables[meth].get(key, {}).get(p)
                rec[meth] = "" if v is None else v
            rows.append(rec)
    bad = check_rows(rows, "Brewster")
    out, n = write_rows("Brewster", rows)
    print(f"Brewster: {n} rows, {bad} sum mismatches -> {out}")
    for k in keys:
        print("  ", k)


if __name__ == "__main__":
    main()
