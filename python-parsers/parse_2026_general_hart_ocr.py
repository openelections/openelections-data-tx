#!/usr/bin/env python3
"""Parse OCR text (ocr_2026.py, DESKEW=1 ABS_COLS=1 --formfeed) of scanned Hart
InterCivic 'Precinct Results Report' PDFs for the November 3, 2026 general.

Each page has a shaded band with the precinct ('100 ... 57 of 251 registered
voters'), then races: a title, a 'Choice  Party  Absentee Voting  Early Voting
Election Day Voting  Total' header, candidate rows '<NAME>  <PARTY>  n p%  n p%
n p%  n p%', and 'Cast Votes:' (n p% pairs), 'Undervotes:' and 'Overvotes:'
(counts only) rows.

OCR is verified with the report's own arithmetic: each row's Total equals the
sum of its method columns, and each race's candidate rows add up to its Cast
Votes row column by column. Single missing values and single-digit OCR
confusions are repaired only when that arithmetic confirms them; everything
else is reported as an anomaly. Ballots Cast is written only when the OCR'd
'N of M registered voters' matches the precinct's Cast + Under + Over votes.

Usage:
  uv run python3 python-parsers/parse_2026_general_hart_ocr.py -c COUNTY FILE.ocr.txt [-o OUT]
"""

import argparse
import os
import re
import sys
from collections import Counter
from difflib import SequenceMatcher

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows, check_rows, party_code  # noqa: E402
from helpers_2026 import precinct_name  # noqa: E402
import parse_2026_general_electionware as EW  # noqa: E402  (fix_ocr_digits, CONFUSE)

METHOD_WORDS = [("absentee", "absentee"), ("early", "early_voting"), ("election", "election_day"),
                ("provisional", "provisional"), ("mail", "mail"), ("total", "total")]
PARTY_FIX = {"REP": "REP", "DEM": "DEM", "LIB": "LIB", "GRN": "GRN", "IND": "IND",
             "LI8": "LIB", "L1B": "LIB", "LIR": "LIB", "DEN": "DEM", "OEM": "DEM", "REF": "REP",
             "RFP": "REP", "GRM": "GRN", "CRN": "GRN"}
NUM = re.compile(r"(?<![\w.%])(\d[\d,]*)(?![\w.%,]|\.\d)")
PCT = re.compile(r"\d+(?:\.\d+)?%")


def sim(a, b):
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def label_kind(s):
    """'Cast Votes:' / 'Undervotes:' / 'Overvotes:' (fuzzy) or None."""
    m = re.match(r"^\s*([A-Za-z][A-Za-z ]{4,14}):?(?=\s{2,}|\s*\d|\s*$)", s)
    if not m:
        return None
    w = m.group(1).strip().lower().replace(" ", "")
    for k in ("castvotes", "undervotes", "overvotes"):
        if sim(w, k) >= 0.75:
            return k
    return None


def is_header(s):
    w = s.strip().split()
    return bool(w) and sim(w[0], "Choice") >= 0.7 and re.search(r"(?i)total|voting|party", s)


def header_columns(s):
    """[(x_center, field)] for each method column + total, from header word positions."""
    cols = []
    for m in re.finditer(r"[A-Za-z]+", s):
        w = m.group(0).lower()
        for key, field in METHOD_WORDS:
            if sim(w, key) >= 0.75 and not any(f == field for _, f in cols):
                cols.append((m.start(), field))
                break
    return cols


def numbers(s, start):
    """Integer count tokens (not percentages) right of `start`: [(end_pos, value)]."""
    out = []
    for m in NUM.finditer(s):
        if m.start() < start:
            continue
        out.append((m.end(), int(m.group(1).replace(",", ""))))
    # a count glued to its percentage: '82100.00%' -> 82 (0.00% only with a 0 count)
    for m in re.finditer(r"(?<![\w.,])(\d{2,})\.(\d{2})%", s):
        if m.start() < start or float(m.group(1) + "." + m.group(2)) <= 100:
            continue
        digits = m.group(1)
        splits = []
        for k in range(1, len(digits)):
            c, p = digits[:k], digits[k:]
            if (len(p) > 1 and p[0] == "0") or float(p + "." + m.group(2)) > 100:
                continue
            pct = float(p + "." + m.group(2))
            if (pct == 0) == (int(c) == 0):
                splits.append((m.start() + k, int(c)))
        if len(splits) == 1:
            out.append(splits[0])
    return sorted(out)


class Columns:
    """Right edges of count columns, learned from rows with every count present."""

    def __init__(self):
        self.edges = {}

    def learn(self, fields, toks):
        for f, (e, _) in zip(fields, toks):
            self.edges.setdefault(f, []).append(e)

    def assign(self, fields, toks):
        """Map count tokens to fields by nearest learned edge; None if unsure."""
        if not all(len(self.edges.get(f, [])) >= 3 for f in fields):
            return None
        med = {f: sorted(self.edges[f])[len(self.edges[f]) // 2] for f in fields}
        out = {}
        for e, v in toks:
            f, d = min(((f, abs(m - e)) for f, m in med.items()), key=lambda t: t[1])
            if d > 4 or f in out:
                return None
            out[f] = v
        return out


def complete(vals, fields):
    """Fill one missing value from total = sum of methods."""
    missing = [f for f in fields if f not in vals]
    methods = [f for f in fields if f != "total"]
    if not missing:
        return vals
    if len(missing) > 1:
        return None
    f = missing[0]
    if f == "total":
        vals[f] = sum(vals[m] for m in methods)
    else:
        v = vals["total"] - sum(vals[m] for m in methods if m != f)
        if v < 0:
            return None
        vals[f] = v
    return vals


def identity_ok(vals, fields):
    methods = [f for f in fields if f != "total"]
    return not methods or vals["total"] == sum(vals[m] for m in methods)


def parse(path, county):
    text = open(path, encoding="utf-8").read()
    rows, anomalies = [], []
    cols = Columns()
    reg = {}     # precinct -> (ballots, registered) as OCR read them
    pages = [[EW.fix_ocr_digits(ln) for ln in page.splitlines()] for page in text.split("\f")]
    labels = page_precincts(pages, anomalies)
    for pageno, (lines, (precinct, band)) in enumerate(zip(pages, labels), 1):
        if precinct and band is not None:
            reg.setdefault(precinct, []).append(lines[band])
        if not precinct:
            anomalies.append(("page without precinct band", f"page {pageno}"))
            continue
        title, office, fields, start = [], None, None, None
        race = []          # rows of the current race
        for ln in lines[band + 1:]:
            s = ln.rstrip()
            st = s.strip()
            if not st:
                continue
            if is_header(st):
                cs = header_columns(s)
                fields = [f for _, f in cs]
                if "total" not in fields:
                    fields.append("total")
                fields = [f for f in fields if f != "total"] + ["total"]
                start = min((x for x, f in cs), default=60) - 12
                t = " ".join(" ".join(title).split())
                if not t:
                    anomalies.append(("race without title", f"{precinct} page {pageno}"))
                    office = ("?", "Unknown Race", "")
                else:
                    office = (t, *normalize_office(t))
                title, race = [], []
                continue
            kind = label_kind(st)
            if fields is None or office is None:
                if not kind and re.search(r"[A-Za-z]{3}", st):
                    title.append(st)
                continue
            if kind:
                toks = numbers(s, start)
                a = cols.assign(fields, toks)  # by position: Under/Over rows may have blank cells
                if a is not None and len(a) == len(fields):
                    vals = a
                elif len(toks) == len(fields):
                    vals = dict(zip(fields, [v for _, v in toks]))
                else:
                    vals = complete(a, fields) if a is not None else None
                if kind == "castvotes":
                    check_race(race, vals, fields, precinct, office, anomalies)
                    continue
                cand = "Under Votes" if kind == "undervotes" else "Over Votes"
                if vals is None and toks and toks[0][1] == 0 and all(v == 0 for _, v in toks):
                    vals = {f: 0 for f in fields}
                if vals is None:
                    anomalies.append(("summary row unreadable", f"{precinct} {office[1]} {st[:100]}"))
                    race_pending(rows, precinct, office, cand)
                else:
                    if not identity_ok(vals, fields):
                        fx = confuse(vals, fields)
                        if fx:
                            vals = fx
                        else:
                            anomalies.append(("summary identity", f"{precinct} {office[1]} {cand} {vals}"))
                    add(rows, precinct, office, "", cand, vals)
                    if not identity_ok(vals, fields):
                        rows[-1]["_bad"] = True
                if kind == "overvotes":
                    office, fields, title = None, None, []
                continue
            # candidate row: name [party] then count/pct pairs
            toks = numbers(s, start)
            if not toks:
                if re.search(r"[A-Za-z]{3}", st) and not race:
                    title.append(st)  # more title text above the header? ignore
                continue
            head = s[:start].rstrip()
            parts = re.split(r"\s{2,}", head.strip())
            party = ""
            if len(parts) > 1 and PARTY_FIX.get(re.sub(r"[^A-Z0-9]", "", parts[-1].upper())):
                party = PARTY_FIX[re.sub(r"[^A-Z0-9]", "", parts.pop().upper())]
            name = " ".join(" ".join(parts).split())
            if not name:
                anomalies.append(("row without name", f"{precinct} {office[1]} {st[:100]}"))
                name = "?"
            vals = None
            if len(toks) == len(fields):
                vals = dict(zip(fields, [v for _, v in toks]))
                if identity_ok(vals, fields):
                    cols.learn(fields, toks)
            else:
                a = cols.assign(fields, toks)
                vals = complete(a, fields) if a is not None else None
                if vals is None:
                    anomalies.append(("candidate values unreadable", f"{precinct} {office[1]} {st[:120]}"))
            if vals is not None and not identity_ok(vals, fields):
                fx = confuse(vals, fields)
                if fx:
                    anomalies.append(("ocr digit repaired (row identity)", f"{precinct} {name} {vals} -> {fx}"))
                    vals = fx
                else:
                    anomalies.append(("row identity", f"{precinct} {office[1]} {name} {vals}"))
            r = add(rows, precinct, office, party, name, vals)
            race.append(r)
    rows = ballots_pass(rows, reg, anomalies)
    for r in [r for r in rows if r["votes"] is None]:
        anomalies.append(("row without value dropped", f"{r['precinct']} {r['office']} {r['candidate']}"))
    rows = [r for r in rows if r["votes"] is not None]
    return rows, anomalies


def column_fields(columns):
    """Column headings ('Absentee Voting', ..., 'Total') -> field names."""
    out = []
    for c in columns:
        w = c.split()[0].lower() if c.split() else ""
        f = next((fld for key, fld in METHOD_WORDS if sim(w, key) >= 0.75), None)
        if f is None:
            raise ValueError(f"unknown column {c!r}")
        out.append(f)
    return [f for f in out if f != "total"] + ["total"]


def parse_json(path, county):
    """Pages transcribed to JSON (ocr_claude_2026.py, or by hand in its schema):
    the same arithmetic checks as for OCR text: row identity, candidates against
    Cast Votes, and ballots by method across a precinct's races."""
    import glob
    import json
    rows, anomalies, reg = [], [], {}
    office = None
    for f in sorted(glob.glob(os.path.join(path, "p*.json"))):
        page = json.load(open(f, encoding="utf-8"))
        precinct = precinct_name(page["precinct"])
        if page.get("ballots_cast") is not None:
            reg[precinct] = {"ballots": page["ballots_cast"], "registered": page.get("registered_voters")}
        for race in page["races"]:
            fields = column_fields(race["columns"])
            t = " ".join(race["title"].split())
            if t:
                office = (t, *normalize_office(t))
            elif office is None:
                anomalies.append(("race without title", f"{precinct} {os.path.basename(f)}"))
                office = ("?", "Unknown Race", "")
            cur = []
            for c in race["candidates"]:
                v = c["votes"]
                vals = dict(zip(fields, v)) if len(v) == len(fields) and None not in v else None
                if vals is None:
                    anomalies.append(("candidate values unreadable", f"{precinct} {office[1]} {c['name']} {v}"))
                elif not identity_ok(vals, fields):
                    anomalies.append(("row identity", f"{precinct} {office[1]} {c['name']} {vals}"))
                party = party_code(c["party"]) if c["party"].strip() else ""
                cur.append(add(rows, precinct, office, party, " ".join(c["name"].split()), vals))
            cv = race["cast_votes"]
            check_race(cur, dict(zip(fields, cv)) if len(cv) == len(fields) and None not in cv else None,
                       fields, precinct, office, anomalies)
            for key, cand in (("undervotes", "Under Votes"), ("overvotes", "Over Votes")):
                v = race[key]
                if len(v) == len(fields) and None not in v:
                    vals = dict(zip(fields, v))
                    add(rows, precinct, office, "", cand, vals)
                    if not identity_ok(vals, fields):
                        rows[-1]["_bad"] = True
                        anomalies.append(("summary identity", f"{precinct} {office[1]} {cand} {vals}"))
                else:
                    race_pending(rows, precinct, office, cand)
    rows = ballots_pass(rows, reg, anomalies)
    for r in [r for r in rows if r["votes"] is None]:
        anomalies.append(("row without value dropped", f"{r['precinct']} {r['office']} {r['candidate']}"))
    return [r for r in rows if r["votes"] is not None], anomalies


def band_line(lines):
    """(index, raw label) of the precinct band: the first non-blank line after
    the 'Run Date' / 'Page N' header line."""
    anchor = None
    for i, ln in enumerate(lines[:20]):
        st = ln.strip()
        if re.search(r"Page\s*\d+\s*$", st) or re.match(r"(?i)^R\w{1,2}n\s*Da\w*\b", st):
            anchor = i
    if anchor is None:
        return None, None
    for j in range(anchor + 1, min(anchor + 4, len(lines))):
        if lines[j].strip():
            return j, re.split(r"\s{3,}", lines[j].strip())[0]
    return None, None


def first_title(lines, band):
    """The first race title on a page (the text line before the first 'Choice' header)."""
    prev = None
    for ln in lines[(band or 0) + 1:]:
        st = ln.strip()
        if not st:
            continue
        if is_header(st):
            return " ".join(prev.split()) if prev else None
        prev = st
    return None


def page_precincts(pages, anomalies):
    """[(precinct, band index)] per page. Band labels are OCR'd from white text on
    a gray band and are unreliable ('800' for 300), but a precinct's pages are
    contiguous and its first page starts with the ballot's first race: pages are
    grouped into blocks at each repeat of that race, and each block takes the
    label most of its pages read."""
    info = [band_line(lines) for lines in pages]
    firsts = [first_title(lines, b) for lines, (b, _) in zip(pages, info)]
    opener = next((t for t in firsts if t), None)
    blocks, cur = [], []
    for k, t in enumerate(firsts):
        if t and opener and sim(t, opener) >= 0.85 and cur:
            blocks.append(cur)
            cur = []
        cur.append(k)
    if cur:
        blocks.append(cur)
    out = [(None, b) for b, _ in info]
    seen = set()
    for blk in blocks:
        votes = Counter(precinct_name(info[k][1]) for k in blk if info[k][1])
        if not votes:
            continue
        lab, n = votes.most_common(1)[0]
        if len(votes) > 1:
            anomalies.append(("band labels disagree in block", f"pages {blk[0] + 1}-{blk[-1] + 1}: {dict(votes)} -> {lab}"))
        if lab in seen:
            anomalies.append(("precinct label repeated", f"{lab} pages {blk[0] + 1}-{blk[-1] + 1}"))
        seen.add(lab)
        for k in blk:
            out[k] = (lab, info[k][0])
    return out


VFIELDS = ["votes", "absentee", "early_voting", "election_day", "provisional", "mail"]


def ballots_pass(rows, reg, anomalies):
    """Every race's candidates + Under + Over equal the precinct's ballots cast, per
    method. Ballots per method = the vector most races agree on (at least 3, and a
    clear majority); it rebuilds one unreadable or inconsistent Under/Over row per
    race, flags races that disagree, and gives the Ballots Cast row."""
    races = {}
    for r in rows:
        races.setdefault((r["precinct"], (r["office"], r["district"])), []).append(r)
    fields = [f for f in VFIELDS if any(f in r for r in rows)]

    def vec(rs):
        return tuple(sum(int(r.get(f) or 0) for r in rs) for f in fields)
    by_prec = {}
    for (p, o), rs in races.items():
        if all(r["votes"] is not None and not r.get("_bad") for r in rs):
            by_prec.setdefault(p, Counter())[vec(rs)] += 1
    ballots = {}
    for p, cnt in by_prec.items():
        (v, n), = cnt.most_common(1)
        if n >= 3 and n > sum(cnt.values()) / 2:
            ballots[p] = v
        else:
            anomalies.append(("ballots per method not found", f"{p} {cnt.most_common(3)}"))
    for (p, o), rs in races.items():
        bc = ballots.get(p)
        if bc is None:
            continue
        if all(r["votes"] is not None and not r.get("_bad") for r in rs) and vec(rs) == bc:
            continue
        susp = [r for r in rs if r["candidate"] in ("Under Votes", "Over Votes")
                and (r["votes"] is None or r.get("_bad"))]
        if len(susp) == 1:
            rest = vec([r for r in rs if r is not susp[0]])
            fill = dict(zip(fields, (b - x for b, x in zip(bc, rest))))
            meth = [f for f in fields if f != "votes"]
            if min(fill.values()) >= 0 and fill["votes"] == sum(fill[f] for f in meth):
                anomalies.append(("summary row rebuilt from ballots", f"{p} {o[0]} {susp[0]['candidate']} {fill}"))
                susp[0].update(fill)
                susp[0].pop("_bad", None)
                continue
        anomalies.append(("race does not match ballots", f"{p} {o[0]} {vec(rs)} vs {bc}"))
    for r in rows:
        r.pop("_bad", None)
    out = []
    for p, bc in ballots.items():
        st = dict(zip(fields, bc))
        out.append(dict(precinct=p, office="Ballots Cast", district="", party="", candidate="", **st))
        rv = registered(st["votes"], reg.get(p, []))
        if rv:
            out.insert(-1, dict(precinct=p, office="Registered Voters", district="", party="", candidate="",
                                votes=rv))
        else:
            anomalies.append(("registered voters not confirmed", f"{p} ballots {st['votes']}: "
                              + str(reg.get(p))[:120]))
    return out + rows


LOOKALIKE = [str.maketrans("sSgqlIiOoZzyB|", "55991110022781"), str.maketrans("sSgqlIiOoZzyB|", "33991110022781")]


def registered(n, bands):
    if isinstance(bands, dict):  # transcribed band: trust M only alongside a matching N
        return bands.get("registered") if bands.get("ballots") == n else None
    return registered_ocr(n, bands)


def registered_ocr(n, bands):
    """M from the bands' 'N of M registered voters = P%' text, accepted only when
    100*N/M (to 2 places) shows up in some band's digits (the printed P%)."""
    cands = Counter()
    pct_digits = []
    for b in bands:
        tail = re.split(r"\s{3,}", b.strip(), 1)[-1]
        for tr in LOOKALIKE:
            t = tail.translate(tr)
            pct_digits.append(re.sub(r"\D", "", t))
            for m in re.finditer(r"\d{2,6}", t):
                v = int(m.group(0))
                if v > n:
                    cands[v] += 1
    ok = [(c, v) for v, c in cands.items()
          if any(f"{100 * n / v:.2f}".replace(".", "") in d for d in pct_digits)]
    return max(ok)[1] if ok else None


def add(rows, precinct, office, party, cand, vals):
    r = dict(precinct=precinct, office=office[1], district=office[2], party=party, candidate=cand,
             votes=None if vals is None else vals["total"])
    if vals is not None:
        for f, v in vals.items():
            if f != "total":
                r[f] = v
    rows.append(r)
    return r


def race_pending(rows, precinct, office, cand):
    rows.append(dict(precinct=precinct, office=office[1], district=office[2], party="", candidate=cand, votes=None))


def confuse(vals, fields):
    """The one single-digit OCR confusion (or dropped digit) that restores
    total = sum of methods (shared with the Electionware OCR parser)."""
    fx = EW.confuse_fix(dict(vals))
    EW.AMBIG.clear()
    if fx:
        return fx
    sols = []  # one extra digit read into a value ('143' read as '1431')
    for f in fields:
        v = str(vals[f])
        for i in range(len(v)):
            if len(v) > 1:
                r2 = dict(vals, **{f: int(v[:i] + v[i + 1:])})
                if identity_ok(r2, fields) and r2 not in sols:
                    sols.append(r2)
    return sols[0] if len(sols) == 1 else None


def check_race(race, cast, fields, precinct, office, anomalies):
    """Candidate rows must add up to Cast Votes; one missing or confused value is
    repaired when that is the only way to make every column agree."""
    if cast is None:
        anomalies.append(("cast votes unreadable", f"{precinct} {office[1]}"))
        return
    key = {"total": "votes"}
    none = [r for r in race if r["votes"] is None]
    if len(none) == 1:
        others = [r for r in race if r is not none[0]]
        fill = {key.get(f, f): cast[f] - sum(int(r.get(key.get(f, f)) or 0) for r in others) for f in fields}
        if min(fill.values()) >= 0:
            none[0].update(fill)
            anomalies.append(("value filled from cast votes", f"{precinct} {office[1]} {none[0]['candidate']}: {fill}"))
        return
    if none:
        return
    diff = {f: cast[f] - sum(int(r.get(key.get(f, f)) or 0) for r in race) for f in fields}
    bad = [f for f in fields if diff[f]]
    if not bad:
        return
    sums = {f: cast[f] - diff[f] for f in fields}
    if not identity_ok(cast, fields) and identity_ok(sums, fields):
        anomalies.append(("cast votes row misread; candidates add up", f"{precinct} {office[1]} {cast} vs {sums}"))
        return
    sols = []
    for r in race:
        opts = []
        for f in bad:
            v = str(r.get(key.get(f, f)) or 0)
            opts.append([int(v[:i] + a + v[i + 1:]) for i, ch in enumerate(v) for a in EW.CONFUSE.get(ch, "")
                         if int(v[:i] + a + v[i + 1:]) - int(v) == diff[f]])
        if all(len(o) == 1 for o in opts):
            new = {key.get(f, f): o[0] for f, o in zip(bad, opts)}
            vals = {f: new.get(key.get(f, f), int(r.get(key.get(f, f)) or 0)) for f in fields}
            if identity_ok(vals, fields):
                sols.append((r, new))
    if len(sols) == 1:
        r, new = sols[0]
        anomalies.append(("ocr digit repaired (cast votes)", f"{precinct} {office[1]} {r['candidate']}: {new}"))
        r.update(new)
    else:
        anomalies.append(("race total mismatch", f"{precinct} {office[1]} {diff}"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--county", required=True)
    ap.add_argument("-o", "--out")
    ap.add_argument("txt", help="OCR text file, or a directory of page JSON files")
    a = ap.parse_args()
    rows, anomalies = (parse_json if os.path.isdir(a.txt) else parse)(a.txt, a.county)
    show = os.environ.get("ALL_ANOMALIES") and anomalies or anomalies[:30]
    for kind, s in show:
        print(f"  ANOMALY {kind}: {s[:170]}")
    if len(anomalies) > len(show):
        print(f"  ... {len(anomalies)} anomalies total")
    bad = check_rows(rows, a.county)
    path, n = write_rows(a.county, rows, a.out)
    print(f"{a.county}: {n} rows, {len(anomalies)} anomalies, {bad} sum mismatches -> {path}")


if __name__ == "__main__":
    main()
