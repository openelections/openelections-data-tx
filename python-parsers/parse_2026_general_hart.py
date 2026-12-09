#!/usr/bin/env python3
"""Parse Hart InterCivic 'Precinct Results Report' PDFs (Microsoft Reporting
Services) for the November 3, 2026 Texas general election.

Per precinct the report prints a header line '<precinct>  <N> of <M> registered
voters = x%', then per race: a title (possibly wrapped), a 'Choice  Party
<methods...>  Total' header, candidate rows '<name> [<party>] <n> <pct>% ...
<total> <pct>%', then 'Cast Votes:', 'Undervotes:' and 'Overvotes:' rows.

Usage:
  uv run python3 python-parsers/parse_2026_general_hart.py -c COUNTY SOURCE.pdf [...]
"""

import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, party_code, to_int, write_rows, check_rows, PARTIES  # noqa: E402
from helpers_2026 import precinct_name  # noqa: E402

PRECINCT_RE = re.compile(
    r"^(\S.*?)\s{2,}([\d,]+)\s+of\s+([\d,]+)\s+registered voters\b", re.I)
PRECINCT_BC_RE = re.compile(r"^(\S.*?)\s{2,}([\d,]+)\s+ballots cast\s*$", re.I)
COUNT_PCT_RE = re.compile(r"(?<![\d.])(\d[\d,]*)\s+-?\d+(?:\.\d+)?%")
PLAIN_NUM_RE = re.compile(r"(?<![\d.%])(\d[\d,]*)(?![\d.%])")
SUMMARY_RE = re.compile(r"^([A-Za-z][A-Za-z \-/]*?):\s+(?:\d[\d,]*(?:\s+-?\d+(?:\.\d+)?%)?\s*)+$")
JUNK_RE = re.compile(
    r"^(precinct results report|canvass results report|official results|registered voters$|"
    r"\d+ of \d+ = |precincts reporting|run time|run date|page \d+|\d+/\d+/\d{4}$)", re.I)

METHODS = [
    (r"absentee voting|absentee|ballot by mail|mail ballots?|by mail|mail", "absentee"),
    (r"ev provisional|ed provisional|provisional voting|provisional", "provisional"),
    (r"early voting|early vote|early", "early_voting"),
    (r"election day voting|election day|eday", "election_day"),
    (r"limited", "limited"),
]


def parse_methods(header):
    """Column header -> ordered list of method field names (excluding Total)."""
    h = re.sub(r"^\s*Choice\s+(?:Party\s+)?", "", header.strip(), flags=re.I)
    h = re.sub(r"\s+Total\s*$", "", h, flags=re.I)
    out = []
    pos = 0
    hl = h.lower()
    while pos < len(hl):
        if hl[pos].isspace():
            pos += 1
            continue
        for pat, field in METHODS:
            m = re.compile(pat).match(hl, pos)
            if m:
                out.append(field)
                pos = m.end()
                break
        else:
            raise ValueError(f"unknown method column in header: {header!r} at {h[pos:]!r}")
    return out


def xlsx_lines(path):
    """Render a Hart report exported to Excel back into report-like text lines:
    cells joined by wide gaps, count/percent pairs as 'n  p%'."""
    import openpyxl
    import warnings
    warnings.filterwarnings("ignore")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    for ws in wb.worksheets:
        if ws.title.lower().startswith("document map"):
            continue
        yield "\f"
        for row in ws.iter_rows(values_only=True):
            cells = [c for c in row if c is not None and c != ""]
            if not cells:
                continue
            if isinstance(cells[0], str) and cells[0].startswith("Precinct Results Report"):
                yield "\f"
            out = []
            for c in cells:
                if isinstance(c, float) and 0 <= c <= 1.0000001 and out and re.fullmatch(r"\d[\d,]*", out[-1]):
                    out[-1] += f" {c * 100:.2f}%"
                elif isinstance(c, (int, float)) and not isinstance(c, bool):
                    out.append(f"{int(c)}")
                else:
                    out.append(str(c).strip())
            yield "    ".join(out)


def page_lines(pdf):
    if pdf.lower().endswith(".xlsx"):
        return list(xlsx_lines(pdf))
    out = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def parse(pdfs, county, verbose=False):
    rows = []
    anomalies = []
    precinct = None
    seen_prec_stats = set()
    title_lines = []
    office = None
    methods = None
    in_block = False
    pending_name = ""
    for pdf in pdfs:
        for raw in page_lines(pdf):
            if "\f" in raw:
                title_lines = []
            line = raw.replace("\f", "")
            s = line.strip()
            if not s:
                continue
            m = PRECINCT_RE.match(s) or PRECINCT_BC_RE.match(s)
            if m and not COUNT_PCT_RE.search(s.split("registered")[0][len(m.group(1)):]) and len(m.group(1)) < 60:
                precinct = precinct_name(m.group(1))
                if precinct not in seen_prec_stats:
                    seen_prec_stats.add(precinct)
                    if m.re is PRECINCT_RE and to_int(m.group(3)) > 0:
                        rows.append(dict(precinct=precinct, office="Registered Voters", district="",
                                         party="", candidate="", votes=to_int(m.group(3))))
                    rows.append(dict(precinct=precinct, office="Ballots Cast", district="",
                                     party="", candidate="", votes=to_int(m.group(2))))
                title_lines = []
                pending_name = ""
                in_block = False
                continue
            if precinct is None or JUNK_RE.match(s):
                continue
            if not in_block and SUMMARY_RE.match(s):
                continue
            if re.match(r"^Choice\s", s):
                if not title_lines and pending_name:
                    title_lines = [pending_name]
                if title_lines:
                    title = " ".join(title_lines)
                    office = (title, *normalize_office(title))
                elif office is None:
                    anomalies.append(("header without title", s))
                methods = parse_methods(s)
                title_lines = []
                in_block = True
                pending_name = ""
                continue
            if in_block:
                lab = SUMMARY_RE.match(s)
                if lab:
                    kind = lab.group(1).lower().strip()
                    rest = s[s.index(":") + 1:]
                    if kind not in ("undervotes", "overvotes"):
                        continue
                    nums = [to_int(x) for x in PLAIN_NUM_RE.findall(rest)]
                    if len(nums) != len(methods) + 1:
                        anomalies.append(("summary count mismatch", s))
                        continue
                    cand = {"undervotes": "Under Votes", "overvotes": "Over Votes"}.get(kind)
                    if cand is None:
                        continue
                    r = dict(precinct=precinct, office=office[1], district=office[2], party="",
                             candidate=cand, votes=nums[-1])
                    r.update(dict(zip(methods, [0] * len(methods))))
                    for f, v in zip(methods, nums[:-1]):
                        r[f] = r.get(f, 0) + v if f == "provisional" else v
                    if methods.count("provisional") > 1:
                        r["provisional"] = sum(v for f, v in zip(methods, nums[:-1]) if f == "provisional")
                    rows.append(r)
                    if kind == "overvotes":
                        in_block = False
                    continue
                counts = list(COUNT_PCT_RE.finditer(s))
                if not counts:
                    # wrapped candidate name (continues on the next row) or a new title
                    pending_name = (pending_name + " " + s).strip()
                    continue
                if len(counts) != len(methods) + 1:
                    anomalies.append(("count mismatch", s))
                    continue
                head = s[:counts[0].start()].rstrip()
                parts = re.split(r"\s{2,}", head)
                party = ""
                if len(parts) > 1 and parts[-1].strip().upper() in PARTIES:
                    party = party_code(parts.pop())
                name = " ".join(p.strip() for p in parts)
                if not party:
                    mp = re.match(r"^(.*\S)\s+(REP|DEM|LIB|GRN|IND)$", name)
                    if mp:
                        name, party = mp.group(1), mp.group(2)
                if pending_name:
                    name = (pending_name + " " + name).strip()
                    pending_name = ""
                vals = [to_int(c.group(1)) for c in counts]
                r = dict(precinct=precinct, office=office[1], district=office[2], party=party,
                         candidate=name, votes=vals[-1])
                prov = 0
                for f, v in zip(methods, vals[:-1]):
                    if f == "provisional":
                        prov += v
                    else:
                        r[f] = v
                if "provisional" in methods:
                    r["provisional"] = prov
                rows.append(r)
                continue
            # outside a block: title text
            if pending_name:
                title_lines.append(pending_name)
                pending_name = ""
            title_lines.append(s)
    return rows, anomalies


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--county", required=True)
    ap.add_argument("-o", "--out")
    ap.add_argument("pdfs", nargs="+")
    a = ap.parse_args()
    rows, anomalies = parse(a.pdfs, a.county)
    for kind, s in anomalies[:25]:
        print(f"  ANOMALY {kind}: {s[:150]}")
    if len(anomalies) > 25:
        print(f"  ... {len(anomalies)} anomalies total")
    bad = check_rows(rows, a.county)
    path, n = write_rows(a.county, rows, a.out)
    print(f"{a.county}: {n} rows, {len(anomalies)} anomalies, {bad} sum mismatches -> {path}")


if __name__ == "__main__":
    main()
