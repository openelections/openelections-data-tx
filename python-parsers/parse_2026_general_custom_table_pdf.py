#!/usr/bin/env python3
"""Parse Electionware "Custom Table" / "Pct by Pct" PDF reports (Grayson,
Caldwell) for the November 3, 2026 Texas general election.

Each page holds one or more table blocks: precincts as rows ('Precinct 101',
'PCT 100'), columns for each choice of one or more side-by-side races. Column
headers are rotated text (read top to bottom, wrapped lines stepping left)
sitting just left of the right edge of their value column. Each race's columns
end with 'Contest Total'; race titles are horizontal text above the headers.
A STATISTICS block (horizontal headers) gives Registered Voters / Ballots Cast.

Write-ins are reported as the 'Write-in Totals' column ('Write-ins'); the
individual 'Write-in: <name>' / 'Not Assigned' columns are skipped. Votes are
totals only (no voting-method breakdown in these reports).

Usage:
  uv run python3 python-parsers/parse_2026_general_custom_table_pdf.py -c COUNTY SOURCE.pdf
"""

import argparse
import os
import re
import sys

import pdfplumber

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, party_code, write_rows, check_rows, drop_empty_races  # noqa: E402

ROW_LABEL_RE = re.compile(r"^(?:Precinct|PCT|Pct)\s+(\S+)$")
NUM_RE = re.compile(r"^\d[\d,]*$")
PARTY_RE = re.compile(r"^(REP|DEM|LIB|GRN|IND|NON)\s+(.+)$")
SKIP_TITLE_RE = re.compile(r"^(VOTE FOR \d+|\d+ of \d+ Precincts Reporting|STATISTICS)$", re.I)


def group_lines(words, tol=3):
    lines = []
    for w in sorted(words, key=lambda w: w["top"]):
        for ln in lines:
            if abs(ln[0] - w["top"]) <= tol:
                ln[1].append(w)
                break
        else:
            lines.append([w["top"], [w]])
    for ln in lines:
        ln[1].sort(key=lambda w: w["x0"])
    return lines


def hclusters(ws, gap=25):
    out = []
    for w in sorted(ws, key=lambda w: w["x0"]):
        if out and w["x0"] - out[-1]["x1"] <= gap:
            out[-1]["text"] += " " + w["text"]
            out[-1]["x1"] = w["x1"]
        else:
            out.append(dict(text=w["text"], x0=w["x0"], x1=w["x1"]))
    return out


def page_blocks(page):
    words = page.extract_words(keep_blank_chars=False)
    upright = [w for w in words if w.get("upright", True)]
    rotated = [w for w in words if not w.get("upright", True)]
    lines = group_lines(upright)
    blocks, cur, prev_bottom = [], None, 58
    for top, ws in lines:
        label_ws = [w for w in ws if w["x1"] < 170]
        nums = [w for w in ws if w["x0"] >= 170 and (NUM_RE.match(w["text"]) or w["text"].endswith("%"))]
        label = " ".join(w["text"] for w in label_ws)
        if (ROW_LABEL_RE.match(label) or label == "Totals") and nums:
            if cur is None:
                cur = dict(top=prev_bottom, rows=[], first=top)
                blocks.append(cur)
            cur["rows"].append((label, nums))
            cur["last"] = top
        else:
            if cur is not None:
                prev_bottom = cur["last"] + 5
                cur = None
    for b in blocks:
        zone = (b["top"], b["first"] - 2)
        b["rot"] = [w for w in rotated if zone[0] < w["top"] < zone[1]]
        b["hdr"] = [w for w in upright if zone[0] < w["top"] < zone[1]]
    return blocks


def columns_of(block):
    xs = []
    for _, nums in block["rows"]:
        for w in nums:
            for c in xs:
                if abs(c["x1"] - w["x1"]) <= 6:
                    c["n"] += 1
                    c["x0"] = min(c["x0"], w["x0"])
                    break
            else:
                xs.append(dict(x1=w["x1"], x0=w["x0"], n=1))
    xs.sort(key=lambda c: c["x1"])
    return xs


def rotated_headers(block, cols):
    # rotated words -> vertical lines by x, then to columns
    vlines = []
    for w in sorted(block["rot"], key=lambda w: w["x0"]):
        for v in vlines:
            if abs(v["x0"] - w["x0"]) <= 2:
                v["ws"].append(w)
                v["x1"] = max(v["x1"], w["x1"])
                break
        else:
            vlines.append(dict(x0=w["x0"], x1=w["x1"], ws=[w]))
    heads = [[] for _ in cols]
    for v in vlines:
        k = next((i for i, c in enumerate(cols) if c["x1"] + 4 >= v["x1"]), None)
        if k is None:
            continue
        heads[k].append(v)
    out = []
    for hs in heads:
        hs.sort(key=lambda v: -v["x0"])  # first line is rightmost
        out.append(" ".join(" ".join(w["text"] for w in sorted(v["ws"], key=lambda w: w["top"])) for v in hs))
    return out


def race_titles(block):
    tl = group_lines([w for w in block["hdr"]], tol=3)
    titles = []
    for top, ws in tl:
        for c in hclusters(ws):
            if SKIP_TITLE_RE.match(c["text"]):
                continue
            for t in titles:
                if c["x0"] < t["x1"] and c["x1"] > t["x0"] and top - t["bottom"] < 20:
                    t["text"] += " " + c["text"]
                    t["x0"], t["x1"], t["bottom"] = min(t["x0"], c["x0"]), max(t["x1"], c["x1"]), top
                    break
            else:
                titles.append(dict(text=c["text"], x0=c["x0"], x1=c["x1"], bottom=top))
    return titles


def parse(pdf_path, county):
    rows, stats = [], {}
    order = []
    anomalies = []
    last_races = None
    with pdfplumber.open(pdf_path) as pdf:
        for pno, page in enumerate(pdf.pages):
            for b in page_blocks(page):
                cols = columns_of(b)
                hdr_text = " ".join(w["text"] for w in b["hdr"])
                if "STATISTICS" in hdr_text or not b["rot"]:
                    # statistics: rotated headers like the races (horizontal if none)
                    if b["rot"]:
                        names = rotated_headers(b, cols)
                    else:
                        names = ["" for _ in cols]
                        for w in b["hdr"]:
                            if w["text"] == "STATISTICS":
                                continue
                            cx = (w["x0"] + w["x1"]) / 2
                            k = min(range(len(cols)), key=lambda i: abs((cols[i]["x0"] + cols[i]["x1"]) / 2 - cx))
                            names[k] += " " + w["text"]
                    names = [re.sub(r"\s+", " ", n).strip() for n in names]
                    for label, nums in b["rows"]:
                        m = ROW_LABEL_RE.match(label)
                        if not m:
                            continue
                        p = m.group(1).lstrip("0") or "0"
                        if p not in order:
                            order.append(p)
                        for w in nums:
                            k = next((i for i, c in enumerate(cols) if abs(c["x1"] - w["x1"]) <= 6), None)
                            n = names[k] if k is not None else ""
                            if w["text"].endswith("%"):
                                continue
                            v = int(w["text"].replace(",", ""))
                            if n.startswith("Registered"):
                                stats.setdefault(p, {})["reg"] = v
                            elif "Ballots Cast" in n and "Total" in n and "Blank" not in n:
                                stats.setdefault(p, {})["bc"] = v
                    continue
                heads = rotated_headers(b, cols)
                # split columns into races at 'Contest Total'
                races, curr = [], []
                for k, h in enumerate(heads):
                    curr.append(k)
                    if h.startswith("Contest Total"):
                        races.append(curr)
                        curr = []
                if curr:
                    anomalies.append(f"page {pno + 1}: trailing columns without Contest Total: {[heads[k] for k in curr]}")
                    races.append(curr)
                titles = race_titles(b)
                race_title = []
                for ks in races:
                    x0, x1 = cols[ks[0]]["x0"] - 30, cols[ks[-1]]["x1"]
                    cand = [t for t in titles if t["x0"] < x1 and t["x1"] > x0]
                    if cand:
                        best = max(cand, key=lambda t: min(t["x1"], x1) - max(t["x0"], x0))
                        race_title.append(best["text"])
                    else:
                        race_title.append(None)
                if any(t is None for t in race_title):
                    if last_races and len(last_races) == len(race_title):
                        race_title = [t or lt for t, lt in zip(race_title, last_races)]
                    else:
                        anomalies.append(f"page {pno + 1}: race without title {race_title}")
                last_races = race_title
                for ks, title in zip(races, race_title):
                    office, district = normalize_office(title or "UNKNOWN")
                    for label, nums in b["rows"]:
                        m = ROW_LABEL_RE.match(label)
                        if not m:
                            continue
                        p = m.group(1).lstrip("0") or "0"
                        if p not in order:
                            order.append(p)
                        byk = {}
                        for w in nums:
                            k = next((i for i, c in enumerate(cols) if abs(c["x1"] - w["x1"]) <= 6), None)
                            if k is not None:
                                byk[k] = int(w["text"].replace(",", ""))
                        tvc = contest = None
                        cand_sum = 0
                        for k in ks:
                            h = heads[k]
                            v = byk.get(k)
                            if v is None:
                                anomalies.append(f"page {pno + 1} {p}: missing value for {h}")
                                continue
                            if h.startswith("Contest Total"):
                                contest = v
                                continue
                            if h.startswith("Total Votes Cast"):
                                tvc = v
                                continue
                            if h.startswith("Write-in:") or h.startswith("Not Assigned") or \
                                    "Unresolved" in h or "Rejected" in h:
                                continue
                            party = ""
                            if h == "Overvotes":
                                cand = "Over Votes"
                            elif h == "Undervotes":
                                cand = "Under Votes"
                            elif h.startswith("Write-in Totals"):
                                cand = "Write-ins"
                                cand_sum += v
                            else:
                                pm = PARTY_RE.match(h)
                                if pm:
                                    party, cand = party_code(pm.group(1)), pm.group(2)
                                else:
                                    cand = h
                                cand_sum += v
                            rows.append(dict(precinct=p, office=office, district=district, party=party,
                                             candidate=cand, votes=v))
                        if tvc is not None and tvc != cand_sum:
                            anomalies.append(f"page {pno + 1} {p} {title}: candidates {cand_sum} != total {tvc}")
    out = []
    for p in order:
        st = stats.get(p, {})
        if "reg" in st:
            out.append(dict(precinct=p, office="Registered Voters", district="", party="", candidate="",
                            votes=st["reg"]))
        if "bc" in st:
            out.append(dict(precinct=p, office="Ballots Cast", district="", party="", candidate="",
                            votes=st["bc"]))
        out += [r for r in rows if r["precinct"] == p]
    return out, anomalies


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--county", required=True)
    ap.add_argument("pdf")
    a = ap.parse_args()
    rows, anomalies = parse(a.pdf, a.county)
    for s in anomalies[:25]:
        print("  ANOMALY", s)
    if len(anomalies) > 25:
        print(f"  ... {len(anomalies)} anomalies")
    rows = drop_empty_races(rows)
    bad = check_rows(rows, a.county)
    path, n = write_rows(a.county, rows)
    print(f"{a.county}: {n} rows, {len(anomalies)} anomalies, {bad} sum mismatches -> {path}")


if __name__ == "__main__":
    main()
