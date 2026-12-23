#!/usr/bin/env python3
"""Parse Panola County's scanned canvass grid for the November 3, 2026 general
election from OCR boxes (ocr_2026.py's .items.json, run with NO_ORIENT=1).

Precincts are columns. Each candidate has an EARLY row, a PRECINCT (election
day) row and a small-print row of their sums; each row ends with its own total.
OCR is checked with that arithmetic: a cell that is missing or misread is
filled in only when early + precinct = sum and the row totals agree.

Usage:
  uv run python3 python-parsers/parse_2026_general_panola.py FILE.items.json
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows  # noqa: E402
from ocr_2026 import _deskewed_lines  # noqa: E402

PRECINCTS = "1 2 3 5 7 8 9 10 12 13 14 18 19 20 22 26 27 28 29".split()
NAME = re.compile(r"^(.*?)\s*\((REP|DEM|LIB|GRN|GREEN|IND|WRITE[- ]?IN)\)?", re.I)
# cells settled from the page image: (page, candidate, row, precinct or 'TOTAL') -> value
FIX = {}
# rows read directly from the page images: title, label, precincts, early, precinct
READ = [
    ("UNITED STATES SENATOR", "TED BROWN (LIB)", PRECINCTS,
     [21, 11, 7, 0, 4, 0, 4, 2, 2, 1, 3, 17, 0, 3, 1, 0, 6, 12, 0],
     [10, 13, 9, 2, 4, 3, 5, 1, 8, 3, 4, 17, 2, 3, 0, 0, 2, 7, 4], 94, 97),
    ("JUSTICE, 15TH COURT OF APPEALS DISTRICT, PLACE 3", "APRIL FARRIS (REP)", PRECINCTS,
     [539, 617, 344, 132, 134, 33, 89, 77, 104, 78, 99, 599, 69, 87, 45, 31, 262, 618, 47],
     [213, 184, 243, 135, 189, 79, 200, 54, 111, 62, 138, 353, 84, 79, 47, 46, 60, 210, 111], 4004, 2598),
    ("COUNTY COMMISSIONER, PRECINCT 2", "DAVID A. COLE (REP)", ["2", "3", "5"],
     [656, 352, 122], [197, 260, 127], 1130, 584),
    ("COUNTY COMMISSIONER, PRECINCT 4", "DALE LAGRONE (REP)", "12 13 14 19 26 28 29".split(),
     [101, 87, 103, 65, 36, 658, 51], [115, 67, 132, 78, 54, 208, 100], 1101, 754),
    ("JUSTICE OF THE PEACE, PRECINCT 1 & 4", "DENISE GRAY (REP)", "1 12 13 14 18 19 20 26 28 29".split(),
     [574, 104, 80, 105, 618, 71, 92, 34, 668, 51], [228, 114, 68, 141, 362, 84, 80, 50, 208, 111], 2397, 1446),
    ("JUSTICE OF THE PEACE, PRECINCT 1 & 4", "NP SEQUOISE GIVENS (DEM)", "1 12 13 14 18 19 20 26 28 29".split(),
     [135, 4, 25, 10, 99, 10, 4, 10, 115, 7], [29, 4, 18, 6, 44, 5, 1, 7, 44, 2], 419, 160),
    ("JUSTICE OF THE PEACE, PRECINCT 2 & 3", "MARIA I. HERNANDEZ (REP)", "2 3 5 7 8 9 10 22 27".split(),
     [672, 355, 127, 145, 35, 98, 80, 59, 317], [196, 263, 130, 201, 82, 200, 59, 60, 82], 1888, 1273),
]
REGISTERED = [1966, 2283, 1471, 509, 864, 307, 772, 364, 444, 375, 516, 2217, 384, 370, 482, 184, 1497, 2466, 385]


TITLE_FIX = [(r"REPRESENTIVE", "REPRESENTATIVE"), (r"ATTORNEYGENERAL", "ATTORNEY GENERAL"),
             (r"DISTRICT(?=\d)", "DISTRICT "), (r"DISRTICT", "DISTRICT"), (r"\b1STH\b|\b1S(?=TH)", "15"),
             (r"\b15 COURT", "15TH COURT"), (r"ATTORNEY PANOLA COUNTY", "ATTORNEY"), (r"PUBLIC RECORDS", "PUBLIC ACCOUNTS")]


def num(t):
    t = t.strip().strip(".,:;'`’\"|*-_ ").replace(",", "")
    t = {"。": "0", "o": "0", "O": "0", "d": "0", "l": "1", "I": "1", "s": "5", "S": "5"}.get(t, t)
    return int(t) if re.fullmatch(r"\d+", t) else None


def grid_columns(lines):
    """x centers of the 19 precinct columns and TOTAL, from the fullest rows."""
    best = []
    for ln in lines:
        xs = [b[3] for b in ln if num(b[4]) is not None]  # right edges: values are right-aligned
        if len(xs) == 20:
            best.append(sorted(xs))
    return [sorted(c)[len(c) // 2] for c in zip(*best)] if best else None


def place(ln, cols, tol):
    out = {}
    for b in ln:
        v = num(b[4])
        if v is None:
            continue
        i = min(range(20), key=lambda i: abs(cols[i] - b[3]))
        if abs(cols[i] - b[3]) <= tol:
            out[i] = v
    return out


def solve(e, p, s, tag, log):
    """Reconcile the three rows; returns (early, precinct) lists."""
    E, Q = [e.get(i) for i in range(19)], [p.get(i) for i in range(19)]
    T = [s.get(i) for i in range(19)]
    # column repairs that also satisfy the row totals
    for it in range(3):
        for i in range(19):
            if E[i] is None and None not in (Q[i], T[i]) and T[i] >= Q[i]:
                E[i] = T[i] - Q[i]
            if Q[i] is None and None not in (E[i], T[i]) and T[i] >= E[i]:
                Q[i] = T[i] - E[i]
        for row, tot in ((E, e.get(19)), (Q, p.get(19))):
            miss = [i for i in range(19) if row[i] is None]
            if tot is not None and len(miss) == 1:
                v = tot - sum(x for x in row if x is not None)
                if v >= 0:
                    row[miss[0]] = v
            if tot is not None and not miss and sum(row) != tot:
                off = tot - sum(row)
                other = Q if row is E else E
                bad = [i for i in range(19) if None not in (T[i], other[i]) and T[i] - other[i] == row[i] + off]
                if len(bad) == 1:
                    log.append(f"fixed {tag} precinct {PRECINCTS[bad[0]]}: {row[bad[0]]} -> {row[bad[0]] + off}")
                    row[bad[0]] += off
    probs = []
    for nm, row, tot in (("EARLY", E, e.get(19)), ("PRECINCT", Q, p.get(19))):
        miss = [PRECINCTS[i] for i in range(19) if row[i] is None]
        if miss and tot is not None and sum(x or 0 for x in row) == tot and \
                all(E[i] is None and Q[i] is None for i in range(19) if row[i] is None):
            continue  # blank columns: race not on those precincts' ballots
        if miss:
            probs.append(f"{nm} missing {miss}")
        elif tot is None or sum(row) != tot:
            probs.append(f"{nm} sum {sum(row)} vs total {tot}")
    odd = [(PRECINCTS[i], E[i], Q[i], T[i]) for i in range(19)
           if None not in (E[i], Q[i], T[i]) and E[i] + Q[i] != T[i]]
    if probs:
        log.append(f"CHECK {tag}: {'; '.join(probs)}; column mismatches {odd}")
    return E, Q


def main():
    with open(sys.argv[1]) as fh:
        pages = json.load(fh)
    rows, log = [], []
    assert sum(REGISTERED) == 17856
    read = {}
    for title, label, precs, early, elec, te, tp in READ:
        assert len(precs) == len(early) == len(elec) and (sum(early), sum(elec)) == (te, tp), label
        read[re.sub(r"\W", "", label)[:12]] = (title, label, precs, early, elec)
    rows += [dict(precinct=p, office="Registered Voters", district="", party="", candidate="", votes=v)
             for p, v in zip(PRECINCTS, REGISTERED)]
    office = None  # a race can continue on the next page
    for pno, items in enumerate(pages, 1):
        lines = _deskewed_lines(items)
        for ln in lines:
            ln.sort(key=lambda b: b[2])
        cols = grid_columns(lines)
        if not cols:
            log.append(f"page {pno}: no full row to place columns")
            continue
        tol = min(b - a for a, b in zip(cols, cols[1:])) * 0.45
        left = cols[0] - (cols[1] - cols[0]) * 0.8
        cur = None
        blocks = []
        for ln in lines:
            text = " ".join(b[4] for b in ln if b[2] < left)
            kind = next((k for k in ("EARLY", "PRECINCT") if re.search(rf"\b{k}\b", text)), None)
            vals = place(ln, cols, tol)
            label = re.sub(r"\s*\b(EARLY|PRECINCT)\b.*$", "", text).strip()
            if kind == "EARLY":
                cur = dict(label=label, office=office, early=vals, precinct={}, sums={})
                blocks.append(cur)
            elif kind == "PRECINCT" and cur:
                cur["precinct"] = vals
                if label:
                    cur["label"] += " " + label
            elif cur and cur["precinct"] and len(vals) >= 3 and not re.search(r"[A-Za-z]{4}", label):
                for k, v in vals.items():
                    cur["sums"].setdefault(k, v)
            elif re.search(r"[A-Za-z]{4}", label) and not re.search(r"Page|NOVEMBER|PRECINCTS|REGISTERED", label):
                if NAME.match(label) and cur is None:
                    pass
                office = label
        for b in blocks:
            tag = f"p{pno} {b['label']}"
            for (fp, cand, row, prec), v in FIX.items():
                if fp == pno and b["label"].startswith(cand):
                    b[row][19 if prec == "TOTAL" else PRECINCTS.index(prec)] = v
            hand = read.pop(re.sub(r"\W", "", b["label"])[:12], None)
            if hand:
                b["office"], b["label"] = hand[:2]
                E = [dict(zip(hand[2], hand[3])).get(x) for x in PRECINCTS]
                Q = [dict(zip(hand[2], hand[4])).get(x) for x in PRECINCTS]
            else:
                E, Q = solve(b["early"], b["precinct"], b["sums"], tag, log)
            if "BALLOTS CAST" in b["label"]:
                o, d, cand, party = "Ballots Cast", "", "", ""
            else:
                lab = re.sub(r"\(\s*\(?\s*", "(", b["label"]).replace("MAYS MID", "MAYES MID").replace("YEARLY", "YEARY").replace("SHONER", "SHOFNER").replace("HUDDLETON", "HUDDLESTON").replace("LEDFORD", "LEDFERD")
                lab = re.sub(r'\s*"BRAD"\s*', ' "BRAD" ', lab).replace("V.ALONZO", "V. ALONZO")
                m = NAME.match(lab)
                cand = (m.group(1) if m else lab).strip()
                party = m.group(2).upper() if m else ""
                if party.startswith("WRITE"):
                    cand, party = cand + " (W)", ""
                party = {"GREEN": "GRN"}.get(party, party)
                title = (b["office"] or "UNKNOWN").upper()
                for pat, rep in TITLE_FIX:
                    title = re.sub(pat, rep, title)
                o, d = normalize_office(re.sub(r"(?<=\d)(St|Nd|Rd|Th)\b", lambda m: m[0].lower(), title.title())
                                        .replace(" Of ", " of ").replace(" The ", " the "))
            for i, prec in enumerate(PRECINCTS):
                if E[i] is None or Q[i] is None:
                    continue
                rows.append(dict(precinct=prec, office=o, district=d, party=party, candidate=cand,
                                 votes=E[i] + Q[i], early_voting=E[i], election_day=Q[i]))
    if read:
        log.append(f"CHECK hand-read rows with no block: {list(read)}")
    for x in log:
        print(" ", x[:260])
    rows.sort(key=lambda r: PRECINCTS.index(r["precinct"]))
    path, n = write_rows("Panola", rows)
    print(f"Panola: {n} rows, {sum(x.startswith('CHECK') for x in log)} unresolved -> {path}")


if __name__ == "__main__":
    main()
