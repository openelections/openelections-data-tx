"""Llano County, March 3, 2026 primary: Hart cumulative + canvass reports.

The PDFs are scans with a text layer. The canvass pages give each precinct's
total per candidate (no vote-type split), followed by Cast Votes, Undervotes,
Overvotes, the ballot counts by type, registration and turnout. Column headings
are rotated and unreadable, so candidate names come from the cumulative pages,
which list them in the same order. Every cell is checked by row
(candidates = cast; cast + under + over = ballots) and by column (Totals row);
one unreadable value per row or column is solved from those sums.

Usage: uv run python3 python-parsers/parse_2026_primary_llano.py -o OUT DEM.pdf REP.pdf
"""
import argparse
import itertools
import re
import subprocess

from helpers_2026 import clean_candidate, normalize_office, write_county_csv

# precinct: ballots by type (absentee, early, election day), read from the PDFs
TAILS = {
    "DEM": {"101": (0, 14, 8), "102": (8, 46, 19), "108": (10, 50, 39), "109": (20, 190, 73),
            "203": (11, 86, 26), "204": (4, 24, 29), "205": (6, 8, 20), "307": (13, 117, 43),
            "410": (15, 138, 56)},
    "REP": {"101": (4, 85, 29), "102": (13, 259, 94), "108": (26, 234, 152), "109": (32, 970, 418),
            "203": (51, 467, 224), "204": (17, 180, 134), "205": (17, 109, 101), "307": (30, 444, 229),
            "410": (72, 1253, 386)},
}
FIXCH = str.maketrans("oOSsBIlZ", "00558112")
TITLE = re.compile(r"^\W*(.+?)\s*[-–]\s*(Democratic|Republican) Party\s*$")
# names the text layer damaged
NAME_FIX = {"Roy": "Chip Roy", "Jessica Mcree -Grabert": "Jessica McRee-Grabert"}
ROW = re.compile(r"^(101|102|108|109|203|204|205|307|410|Totals)\b(?! *\d+ of)(.*)")
# (party, first canvass column total) -> names the text layer lost
NAMES = {("REP", 1): ["August Pfluger"], ("REP", 33): ["Lisa Simpson"]}
# rows read from the page images, where the text layer is garbled:
# (party, canvass race index, precinct) -> candidates, cast, under, over
ROWS = {
    ("DEM", 26, "101"): [20, 1, 21, 1, 0],
    ("DEM", 26, "205"): [32, 1, 33, 1, 0],
    ("DEM", 28, "Totals"): [986, 60, 1046, 27, 0],
    ("DEM", 30, "203"): [122, 1, 123, 0, 0],
    ("DEM", 30, "307"): [168, 1, 169, 4, 0],
    ("DEM", 30, "410"): [205, 1, 206, 3, 0],
    ("REP", 0, "101"): [6, 0, 47, 2, 61, 0, 0, 1, 117, 1, 0],
    ("REP", 0, "102"): [23, 0, 124, 3, 212, 0, 2, 1, 365, 1, 0],
    ("REP", 0, "307"): [73, 2, 282, 8, 316, 1, 2, 6, 690, 12, 1],
    ("REP", 0, "Totals"): [572, 29, 2288, 56, 2886, 9, 22, 38, 5900, 129, 1],
    ("REP", 2, "101"): [1, 15, 1, 96, 0, 0, 1, 0, 0, 0, 0, 114, 4, 0],
    ("REP", 2, "102"): [3, 29, 6, 315, 2, 0, 1, 3, 2, 0, 1, 362, 4, 0],
    ("REP", 2, "108"): [3, 36, 6, 339, 1, 2, 2, 5, 1, 0, 1, 396, 16, 0],
    ("REP", 2, "109"): [6, 140, 10, 1228, 2, 4, 4, 4, 3, 1, 1, 1403, 17, 0],
    ("REP", 2, "205"): [1, 12, 5, 203, 0, 0, 2, 0, 0, 0, 1, 224, 3, 0],
    ("REP", 2, "Totals"): [39, 702, 104, 4932, 26, 15, 24, 28, 10, 2, 12, 5894, 136, 0],
}


def num(tok):
    t = tok.translate(FIXCH).replace(",", "").replace(".", "")
    return int(t) if t.isdigit() else None


def pages(path):
    return subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True,
                          check=True).stdout.split("\f")


def cut_tail(toks, tail):
    want = "".join(map(str, tail))
    for i in range(len(toks)):
        s = "".join(str(num(t)) if num(t) is not None else "?" for t in toks[i:])
        if s.startswith(want):
            return toks[:i]
    return None


def fit(toks, n, ballots):
    """Values for n candidates + cast, under, over; None where unreadable."""
    want = n + 3
    cands = []

    def ok(v):
        c, cast, u, o = v[:n], v[n], v[n + 1], v[n + 2]
        if None not in c and cast is not None and sum(c) != cast:
            return False
        return None in (cast, u, o) or cast + u + o == ballots

    m = len(toks)
    if m >= want:
        for joins in itertools.combinations(range(1, m), m - want):
            out = []
            for i, t in enumerate(toks):
                if i in joins:
                    out[-1] += t
                else:
                    out.append(t)
            cands.append([num(t) for t in out])
    elif want - m <= 2:
        for gaps in itertools.combinations(range(want), want - m):
            it = iter(toks)
            cands.append([None if i in gaps else num(next(it)) for i in range(want)])
    good = [v for v in cands if ok(v)]
    if m == want and not good:
        return cands[0], "row does not add up"
    # several placements of a missing number can fit; keep only agreed cells
    if good:
        return [c[0] if len(set(c)) == 1 else None for c in zip(*good)], None
    return [None] * want, "unreadable row"


def solve(rows, totals, ballots, n):
    changed = True
    while changed:
        changed = False
        for p, v in rows.items():
            for idx, tot in ((range(n), v[n]), (range(n, n + 3), ballots[p])):
                miss = [i for i in idx if v[i] is None]
                if tot is not None and len(miss) == 1:
                    v[miss[0]] = tot - sum(v[i] for i in idx if v[i] is not None)
                    changed = True
            if v[n] is None and None not in v[:n]:
                v[n] = sum(v[:n])
                changed = True
        for i in range(n + 3):
            miss = [p for p in rows if rows[p][i] is None]
            if totals[i] == 0 and miss:
                for p in miss:
                    rows[p][i] = 0
                changed, miss = True, []
            if totals[i] is not None and len(miss) == 1:
                rows[miss[0]][i] = totals[i] - sum(r[i] for r in rows.values() if r[i] is not None)
                changed = True
            elif totals[i] is None and not miss:
                totals[i] = sum(r[i] for r in rows.values())
                changed = True


def parse(path):
    party, names, races = None, {}, []
    order = []
    for text in pages(path):
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        canvass = sum(bool(ROW.match(l)) for l in lines) >= 2
        race = None
        for l in lines:
            m = TITLE.match(l)
            if m:
                party = m.group(2)[:3].upper()
                if canvass:
                    race = m.group(1)
                    if not races or races[-1][0] != race:
                        races.append((race, {}))
                else:
                    race = len(order)
                    order.append((m.group(1), []))
                continue
            if race is None:
                continue
            if canvass:
                m = ROW.match(l)
                if m and m.group(1) not in races[-1][1]:
                    races[-1][1][m.group(1)] = m.group(2).split()
            elif "%" in l and not re.match(r"^\W*(Ca ?st|Under|Over|Choice)", l):
                m = re.match(r"^\W*([A-Za-z].*?)(?:\s{2,}|\s+\d+\s+[\d.]+\s*%)", l)
                if m:
                    order[-1][1].append(m.group(1))
    return party, order, races


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("pdfs", nargs="+")
    a = ap.parse_args()
    out, notes = [], 0
    for path in a.pdfs:
        party, order, races = parse(path)
        tails = TAILS[party]
        ballots_all = {p: sum(t) for p, t in tails.items()}
        if len(order) != len(races):
            print(f"{party}: {len(order)} cumulative races, {len(races)} canvass races")
        for i, (title, raw) in enumerate(races):
            names = NAMES.get((party, i)) or (order[i][1] if i < len(order) else [])
            n = len(names)
            precs = [p for p in raw if p != "Totals"]
            tot_tail = tuple(sum(tails[p][k] for p in precs) for k in range(3))
            bal = sum(tot_tail)
            rows, msgs = {}, []
            for p in precs:
                if (party, i, p) in ROWS:
                    rows[p] = list(ROWS[party, i, p])
                    continue
                head = cut_tail(raw[p], tails[p])
                rows[p], msg = fit(head, n, ballots_all[p]) if head is not None else ([None] * (n + 3), "no tail")
                if msg:
                    msgs.append(f"{p} {msg}: {' '.join(raw[p])[:80]}")
                    if msg.startswith("row"):
                        rows[p] = [None] * (n + 3) if n > 1 else rows[p]
            if (party, i, "Totals") in ROWS:
                totals, msg = list(ROWS[party, i, "Totals"]), None
            else:
                head = cut_tail(raw.get("Totals", []), tot_tail)
                totals, msg = fit(head, n, bal) if head is not None else ([None] * (n + 3), "no tail")
            if msg:
                msgs.append(f"Totals {msg}: {' '.join(raw.get('Totals', []))[:80]}")
            solve(rows, totals, ballots_all, n)
            for p, v in rows.items():
                if None in v or min(v) < 0 or sum(v[:n]) != v[n] or sum(v[n:]) != ballots_all[p]:
                    msgs.append(f"UNRESOLVED {p} {v}")
            for k in range(n + 3):
                col = [r[k] for r in rows.values()]
                if None not in col and totals[k] is not None and sum(col) != totals[k]:
                    msgs.append(f"UNRESOLVED column {k} {col} != {totals[k]}")
            if i < len(order) and re.sub(r"\W|\d", "", order[i][0])[-12:].lower() != re.sub(r"\W|\d", "", title)[-12:].lower():
                msgs.append(f"title mismatch: {order[i][0]}")
            if msgs or not n:
                notes += 1
                print(f"{party} {i} {title} {names} {totals}")
                for m in msgs:
                    print("    ", m)
            office, district = normalize_office(title)
            for p in precs:
                for name, v in zip(names, rows[p]):
                    out.append(dict(county="Llano", precinct=p, office=office, district=district, party=party,
                                    candidate=NAME_FIX.get(clean_candidate(name), clean_candidate(name)), votes=v))
    write_county_csv(a.out, "Llano", out, ["county", "precinct", "office", "district", "party", "candidate", "votes"])
    print(f"Llano: {len(out)} rows, {notes} races with notes")


if __name__ == "__main__":
    main()
