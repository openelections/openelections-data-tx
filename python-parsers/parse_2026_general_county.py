#!/usr/bin/env python3
"""
Parse the Texas Secretary of State "County by County Canvass Report" for the
2026 November 3 general election into a county-level results CSV, used as the
baseline that the 2026 general precinct files are checked against.

Source PDF: ~/code/openelections-sources-tx/2026/general/CountyByCountyCanvassReport.pdf
Output:    2026/20261103__tx__general__county.csv

The layout is the same as the primary canvass report, so the column, name and
row machinery of parse_2026_primary_county.py is reused. Differences handled here:
  * An office starts where a bold title sits at the top-left of a page (the
    title is printed only on an office's first page); candidate names that
    reach into the title band on continuation pages are regular weight, so
    they can no longer be mistaken for a title.
  * Write-in candidates are marked [W]: they get a blank party and a "(W)"
    suffix, as in most precinct files.
  * Office names follow the 2026 general precinct files (the SOS titles,
    e.g. "Comptroller of Public Accounts", "Justice, Supreme Court" + Place),
    so precinct sums join to this file directly.
  * Each county row is checked against the report's Total Votes column, and
    each office's county rows against its TOTAL VOTES row.
"""

import csv
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(__file__))
import parse_2026_primary_county as P  # noqa: E402
from natural_pdf import PDF  # noqa: E402

SRC = os.path.expanduser(
    "~/code/openelections-sources-tx/2026/general/CountyByCountyCanvassReport.pdf"
)
DST = "2026/20261103__tx__general__county.csv"

BANNER = {
    "Texas Secretary of State",
    "County by County Canvass Report",
    "2026 NOVEMBER GENERAL ELECTION",
    "November 03, 2026",
}
COUNTY_FIX = {"MCLENNAN": "McLennan", "MCMULLEN": "McMullen", "MCCULLOCH": "McCulloch",
              "DEWITT": "DeWitt", "LASALLE": "La Salle", "LA SALLE": "La Salle"}


# Names the wrap-joining heuristics get wrong, checked against the county precinct
# files (a real word boundary at a wrap, glued as if it were a mid-word split).
NAME_FIX = {"PENNY MORALESSHAW": "PENNY MORALES SHAW"}


def county_name(c):
    c = c.strip().upper()
    return COUNTY_FIX.get(c, " ".join(w.capitalize() for w in c.split()))


def clean_elements(page):
    out = []
    for e in page.find_all("text"):
        t = e.text.strip()
        if not t or t in BANNER or t.startswith("Page ") or re.fullmatch(r"\d{4}-\d\d-\d\d.*", t):
            continue
        out.append(e)
    return out


def tc(s):
    """Title-case an SOS title: ordinals lowercase (15TH -> 15th), small words lowercase."""
    small = {"of", "the", "at", "and"}
    out = []
    for i, w in enumerate(s.split()):
        lw = w.lower()
        if re.fullmatch(r"\d+(st|nd|rd|th),?", lw):
            out.append(lw)
        elif i and lw.strip(",") in small:
            out.append(lw)
        else:
            out.append(w[:1].upper() + w[1:].lower())
    return " ".join(out)


def normalize_office(title):
    """Map an SOS office title to (office, district) as used in the precinct files."""
    t = re.sub(r"\s+", " ", title.strip())
    u = t.upper()
    unexp = bool(re.search(r"-\s*UNEXPIRED TERM$", u))
    base = re.sub(r"\s*-\s*UNEXPIRED TERM$", "", t)
    ub = base.upper()
    dist = re.search(r"DISTRICT,? (\d+)$", ub)
    place = re.search(r"PLACE (\d+)$", ub)
    if ub == "U. S. SENATOR":
        return "U.S. Senate", ""
    if ub.startswith("U. S. REPRESENTATIVE"):
        return "U.S. House", dist.group(1)
    if ub.startswith("STATE SENATOR"):
        return "State Senate", dist.group(1)
    if ub.startswith("STATE REPRESENTATIVE"):
        return "State House", dist.group(1)
    if ub.startswith("MEMBER, STATE BOARD OF EDUCATION"):
        return "State Board of Education" + (", Unexpired Term" if unexp else ""), dist.group(1)
    if re.fullmatch(r"(JUSTICE, SUPREME COURT|JUDGE, COURT OF CRIMINAL APPEALS), PLACE \d+", ub):
        return tc(ub[: place.start()].rstrip(", ")) + (", Unexpired Term" if unexp else ""), "Place " + place.group(1)
    if ub == "CHIEF JUSTICE, SUPREME COURT":
        return "Chief Justice, Supreme Court", ""
    name = tc(base)
    if unexp:
        name += ", Unexpired Term"
    return name, ""


def add_unmarked_columns(cols, els, top, hi):
    """A long wrapped candidate name can push that candidate's party marker off
    the page. Such a column still has vote numbers: in a data row, numbers left
    of the rightmost (Total) one that match no marker column become columns of
    their own, with party '?' (filled from the precinct files later)."""
    rows = defaultdict(list)
    for e in els:
        if top + 12 <= e.top <= hi and P.is_num(e.text.strip()):
            rows[round(e.top)].append(e)
    best = max(rows.values(), key=len, default=[])
    if len(best) <= len(cols) + 1:
        return cols
    extra = []
    for e in sorted(best, key=lambda e: e.x0)[:-1]:
        if all(abs(e.x0 - c["x"]) > 30 for c in cols + extra):
            extra.append({"x": round(e.x0), "cx": round((e.x0 + e.x1) / 2), "party": "?"})
    return sorted(cols + extra, key=lambda c: c["x"])


def split_merged(frags, cols):
    """Adjacent name cells can touch, so the PDF text layer fuses the end of one
    cell's line with the start of the next ('MCLAUGHLI' + 'CASTELLAN'). Split any
    fragment whose characters straddle the midpoint between two marker columns."""
    if len(cols) < 2:
        return frags
    centers = [c["cx"] for c in cols]
    bounds = [(a + b) / 2 for a, b in zip(centers, centers[1:])]
    out = []
    for f in frags:
        try:
            chars = list(f.chars)
        except Exception:
            chars = []
        if not chars:
            out.append(f)
            continue
        groups = defaultdict(list)
        for c in chars:
            groups[sum(1 for b in bounds if (c.x0 + c.x1) / 2 > b)].append(c)
        if len(groups) < 2:
            out.append(f)
            continue
        for _, g in sorted(groups.items()):
            g = [c for c in g]
            while g and not g[0].text.strip():
                g.pop(0)
            while g and not g[-1].text.strip():
                g.pop()
            if g:
                out.append(P.Frag("".join(c.text for c in g), g[0].x0, g[-1].x1, f.top))
    return out


def page_blocks(page):
    els = clean_elements(page)
    title_els = sorted((e for e in els if "Bold" in (e.fontname or "") and 110 <= e.top <= 145 and e.x0 < 640),
                       key=lambda e: e.x0)
    office = normalize_office(" ".join(e.text.strip() for e in title_els)) if title_els else None
    els = [e for e in els if e not in title_els]

    clusters = P.cluster_markers(els)
    infos = []
    for ci, cluster in enumerate(clusters):
        top = min(m.top for m in cluster)
        cols = add_unmarked_columns(P.column_defs(cluster), els, top,
                                    min(m.top for m in clusters[ci + 1]) - 75 if ci + 1 < len(clusters) else 600)
        names = P.assign_to_columns(split_merged(P.name_fragments(top, els, set()), cols), cols)
        infos.append({"top": top, "cols": cols, "names": names})
    blocks = []
    for ci, info in enumerate(infos):
        lo = info["top"] + 12
        hi = infos[ci + 1]["top"] - 75 if ci + 1 < len(infos) else 600
        data = [e for e in els if lo <= e.top <= hi]
        has_county = any(e.text.strip() == "County" and info["top"] - 25 <= e.top <= info["top"] + 12 for e in els)
        blocks.append({**info, "has_county": has_county, "rows": P.extract_rows(data, info["cols"])})
    return office, blocks


def num(v):
    return int(v.replace(",", "")) if v else None


def emit(offices, problems):
    out = []
    for off in offices:
        office, district = off["office"], off["district"]
        secs = off["sections"]
        primary = next((s for s in secs if s["has_county"]), None)
        if primary is None:
            problems.append(f"{office} {district}: no county section")
            continue
        overflows = [s for s in secs if s is not primary]
        counties, matrix, totals, grand = [], [], [], None
        for county, votes, total in primary["rows"]:
            if county and county.upper() == "TOTAL VOTES":
                grand = (votes, total)
                continue
            if county is None:
                continue
            counties.append(county)
            matrix.append([num(v) for v in votes])
            totals.append(num(total))
        cands = [(n, c["party"]) for n, c in zip(primary["names"], primary["cols"])]
        grand_votes = [num(v) for v in grand[0]] if grand else []
        grand_total = num(grand[1]) if grand else None
        for ov in overflows:
            rows = ov["rows"]
            if len(rows) < len(counties):
                problems.append(f"{office} {district}: overflow has {len(rows)} rows for {len(counties)} counties")
                continue
            for i in range(len(counties)):
                matrix[i].extend(num(v) for v in rows[i][1])
                if rows[i][2]:
                    totals[i] = num(rows[i][2])
            if len(rows) > len(counties):
                grand_votes.extend(num(v) for v in rows[len(counties)][1])
                if rows[len(counties)][2]:
                    grand_total = num(rows[len(counties)][2])
            cands += [(n, c["party"]) for n, c in zip(ov["names"], ov["cols"])]
        for i, county in enumerate(counties):
            vs = matrix[i]
            if None in vs or len(vs) != len(cands):
                problems.append(f"{office} {district} {county}: missing value {vs}")
            elif totals[i] is not None and sum(vs) != totals[i]:
                problems.append(f"{office} {district} {county}: candidates {sum(vs)} != total {totals[i]}")
        sums = [sum((m[j] or 0) for m in matrix if j < len(m)) for j in range(len(cands))]
        if grand_votes and None not in grand_votes and sums != grand_votes:
            problems.append(f"{office} {district}: county sums {sums} != TOTAL VOTES {grand_votes}")
        if grand_total is not None and sum(sums) != grand_total:
            problems.append(f"{office} {district}: sum {sum(sums)} != grand total {grand_total}")
        for i, county in enumerate(counties):
            for j, (name, party) in enumerate(cands):
                v = matrix[i][j] if j < len(matrix[i]) else None
                if v is None:
                    continue
                name = NAME_FIX.get(name, name)
                write_in = party == "W"
                out.append({"county": county_name(county), "office": office, "district": district,
                            "party": "" if write_in else party,
                            "candidate": name + (" (W)" if write_in else ""), "votes": v})
    return out


def fill_unknown_party(rows, problems):
    """Party '?' (marker cut off in the PDF cell): take the party that the
    precinct files of the race's counties give the same candidate in the same
    race (at least two name words in common). One party for the candidate
    across all counties, or blank if no precinct file gives one."""
    def words(s):
        return set(re.findall(r"[A-Z]{3,}", s.upper()))

    unknown = defaultdict(list)
    for r in rows:
        if r["party"] == "?":
            unknown[(r["office"], r["district"], r["candidate"])].append(r)
    for (office, district, cand), rs in unknown.items():
        parties = set()
        for r in rs:
            f = f"2026/counties/20261103__tx__general__{r['county'].lower().replace(' ', '_')}__precinct.csv"
            if not os.path.exists(f):
                continue
            for pr in csv.DictReader(open(f)):
                if pr["office"].lower() == office.lower() and pr["district"] in (district, "NA" if not district else district) \
                        and len(words(cand) & words(pr["candidate"])) >= 2 and pr["party"]:
                    parties.add(pr["party"])
        party = parties.pop() if len(parties) == 1 else ""
        for r in rs:
            r["party"] = party
        counties = ", ".join(r["county"] for r in rs)
        problems.append(f"note: {office} {district} {cand} ({counties}): party marker cut off in the PDF; "
                        + (f"{party} from the precinct files" if party else
                           f"left blank (precinct files give {sorted(parties) or 'none'})"))


def main():
    P.page_blocks = page_blocks  # assemble_offices looks it up in its module
    P.PARTY_MAP.update({"W": "W"})
    pdf = PDF(SRC)
    print(f"{len(pdf.pages)} pages", file=sys.stderr)
    offices = P.assemble_offices(pdf.pages)
    problems = []
    rows = emit(offices, problems)
    fill_unknown_party(rows, problems)
    with open(DST, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["county", "office", "district", "party", "candidate", "votes"],
                           lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} rows, {len(offices)} offices, "
          f"{len({r['county'] for r in rows})} counties to {DST}", file=sys.stderr)
    for p in problems:
        print("PROBLEM", p, file=sys.stderr)
    dup = [k for k, v in Counter((r["county"], r["office"], r["district"], r["candidate"]) for r in rows).items() if v > 1]
    print(f"{len([p for p in problems if not p.startswith('note')])} problems, {len(dup)} duplicate keys", file=sys.stderr)


if __name__ == "__main__":
    main()
