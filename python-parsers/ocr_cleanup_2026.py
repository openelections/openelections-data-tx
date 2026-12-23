#!/usr/bin/env python3
"""Clean OCR artifacts in a 2026 general county precinct CSV produced from
PaddleOCR text (ocr_2026.py output).

- Summary labels misread by OCR ('Qvervotes', 'Contest Totais', 'Total Votes
  Casi') are mapped to Over/Under Votes or dropped (totals rows).
- A party glued to the name ('REPAmy Fuston') is split off; spacing around
  quoted nicknames is normalized ('Gary"GJ"Walton' -> 'Gary "GJ" Walton').
- Office titles: OCR digit fixes ('11Oth' -> '110th'), abbreviations, then
  titles that differ only by OCR noise are merged into the spelling used by the
  most precincts.
- Candidate names within each race are merged the same way ('Maggie Etlis' ->
  'Maggie Ellis'), and so are precinct labels that are near-identical.

Rows that would collide after merging are reported, not overwritten.

Usage:
  uv run python3 python-parsers/ocr_cleanup_2026.py FILE.csv [--dry-run]
"""

import argparse
import csv
import os
import re
import sys
from collections import Counter, defaultdict
from difflib import SequenceMatcher

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, expand_abbrev  # noqa: E402

# local-candidate spellings checked against the page images, for OCR variants
# with no non-OCR county to settle them
VERIFIED = {("Briscoe", 'Gilbert "Cotton" Ellict'): 'Gilbert "Cotton" Elliot'}
# method cells OCR misread with no unique arithmetic repair; the race total and the
# canvass agree with the row's votes: (county, precinct, office, candidate) -> cells
CELL_FIX = {
    ("Bailey", "1", "Chief Justice, 15th Court of Appeals District", "Jerry Zimmerer"): {"absentee": "1"},
    ("Bailey", "4", "U.S. Senate", "Write-ins"): {"election_day": "0"},
}
STAT_OFFICES = {"Registered Voters", "Ballots Cast"}
LABELS = {"overvotes": "Over Votes", "over votes": "Over Votes", "undervotes": "Under Votes",
          "under votes": "Under Votes", "write-in totals": "Write-ins", "write-ins": "Write-ins"}
DROP = ["contest totals", "total votes cast", "not assigned"]


def sim(a, b):
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


KEEP = {"FOR", "AGAINST", "YES", "NO"}


def fix_label(cand):
    low = cand.lower().strip()
    toks = low.split()
    if toks and toks[0].upper() in KEEP and not any(re.search(r"[a-z]{4,}", t) for t in toks[1:]):
        return cand.split()[0] if len(toks) == 1 else toks[0].upper()  # 'For' as printed; 'FOR wwi.', 'FOR 126 52:50%'
    if len(toks) > 1:
        for v in LABELS.values():
            if sim(toks[-1], v.replace(" ", "").lower()) >= 0.85 and len(toks[-1]) >= 8:
                return v  # 'amwi Overvotes'
    if re.search(r"write\W*[il1|]{0,2}n\s*:", low) or (re.match(r"w\W?r?[il]?te\W*[il1]n\b", low) and "total" not in low):
        return None  # an individual write-in line (only Write-In Totals is kept)
    core = " ".join(t for t in low.split() if len(t) > 2 and not re.search(r"\d", t))
    if core != low and core in LABELS:
        return LABELS[core]
    for k, v in LABELS.items():
        if low == k or (len(low) > 6 and sim(low, k) >= 0.8):
            return v
    for d in DROP:
        if sim(low, d) >= 0.8:
            return None
    return cand


NAME_PART = re.compile(r"""^(?:[A-Z][a-z'\-]+\.?|[A-Z]\.|Mc[A-Z][a-z]+|Mac[A-Z][a-z]+|D[ei][A-Z][a-z]+|"[^"]+"|\([^)]+\)|Jr\.?|Sr\.?|II|III|IV|[A-Z][a-z]*-[A-Z][a-z]+)$""")


def good_tok(t):
    return bool(NAME_PART.match(t)
                or re.fullmatch(r"[A-Z][a-z]+(?:['\-][A-Z]?[a-z]+)*\.?,?", t)
                or re.fullmatch(r"[A-Z]\.?[A-Z][a-z'\-]{2,}\.?", t)  # 'M.Meyer'
                or re.fullmatch(r"[A-Z][a-z]+(?:[A-Z][a-z]+)+\.?", t)  # glued 'JamesTalarico'
                or re.fullmatch(r'"[^"]+"', t)
                or t.lower() in {"de", "la", "van", "von", "del", "da", "der", "st."})


def strip_junk_tail(cand):
    """Drop OCR junk after a name: dotted leaders read as letters ('Mike
    Redwine WMVA..M'), stamps. Only for mixed-case names."""
    cand = re.split(r"…|\.{3,}|∴", cand)[0].strip()
    toks = [t.strip("·,;:`'") or t for t in cand.split()]
    if not any(re.search(r"[a-z]", t) for t in toks):
        return cand  # an all-caps county: leave alone
    while len(toks) > 1 and not good_tok(toks[-1]):
        toks.pop()
    return " ".join(toks)


# party prefixes as OCR reads them: 'LI8', 'L.I8', 'LiB', 'DEN,I', 'REP.', 'DEMi'
PARTY_OCR = re.compile(r"^(R\W?E\W?P|D\W?E\W?[MN]|L\W?[Ii1l|]\W?[B8]|G\W?R\W?N|I\W?N\W?D)"
                       r"(?:[,.]?[iIl](?=[\s.:,·']))?(?:[\s.:,·']+|(?=[A-Z][a-z.]))(.+)$")


def fix_name(cand, party):
    if cand == "?":
        return cand, party
    cand = re.sub(r"^[^\w\"(]+", "", cand)
    m = PARTY_OCR.match(cand)
    if m:
        p = {"R": "REP", "D": "DEM", "L": "LIB", "G": "GRN", "I": "IND"}[m.group(1)[0]]
        if not party or party == p:
            party, cand = p, m.group(2)
    cand = re.sub(r"(?<=[a-z]{2})([A-Z]\.)(?=\s|$)", r" \1", cand)  # 'BrandiS.' -> 'Brandi S.'
    cand = re.sub(r"\b([A-Z])[.,](?=[A-Z][a-z])", r"\1. ", cand)  # 'M,Meyer' -> 'M. Meyer'
    cand = re.sub(r"(?<![A-Za-z.])([A-Z])\.(?=[A-Z]{3,}\b)", r"\1. ", cand)  # 'V.ALONZO' -> 'V. ALONZO'
    cand = re.sub(r"(?<=[a-z]{2})I\b", "l", cand)  # 'HilI' -> 'Hill'
    cand = re.sub(r"(?<=\w)(?:\.{2,}|_+)(?=\s|$)", "", cand)  # 'Bing..', 'Richey_'
    cand = re.sub(r"(?<=[a-z])[:·](?=[A-Z])|(?<=[a-z])['.,](?=[A-Z][a-z])", " ", cand)
    cand = re.sub(r"\bl(?=[bcdfghjkmnpqrstvwxz][a-z])", "I", cand)  # 'lvy' -> 'Ivy'
    cand = re.sub(r"[“”„″]", '"', cand)
    cand = re.sub(r'\s*"\s*([^"]+?)\s*"\s*', r' "\1" ', cand).strip()
    cand = strip_junk_tail(cand)
    cand = re.sub(r"\s+", " ", cand)
    return cand, party


def fix_title(t):
    t = re.sub(r"(?<=[a-z])[.·'](?=[A-Za-z])", " ", t)  # 'Lieutenant.Governor', 'Ct of.App'
    t = re.sub(r"(?<=[A-Z]{2})[.·'](?=[A-Z]\b)", " ", t)  # 'PROPOSITION.A'
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\b(\d) (\d*(?:st|nd|rd|th)\b)", r"\1\2", t)  # '1 5th' -> '15th'
    t = re.sub(r"(?<=\d) (?=(st|nd|rd|th)\b)", "", t)  # '1 st' -> '1st'
    t = re.sub(r"(?<=\d)[Oo](?=\d|th\b|st\b|nd\b|rd\b)", "0", t)
    t = re.sub(r"(?<=\d)[Il](?=\d|th\b)", "1", t)
    t = re.sub(r"\b(Pct|PI|Pl|Place|District|Dist)(?=\d)", r"\1 ", t)
    return expand_abbrev(t)


def known_offices():
    """(office, district) pairs from the county files not produced by OCR."""
    import glob
    here = os.path.dirname(os.path.abspath(__file__))
    ocr = {f.split(" County")[0].replace("2026 ", "").lower().replace(" ", "_")
           for f in os.listdir(os.path.join(here, "ocr_txt", "2026_general")) if f.endswith(".ocr.txt")}
    out = Counter()
    for f in glob.glob(os.path.join(here, "..", "2026", "counties", "20261103__tx__general__*__precinct.csv")):
        if os.path.basename(f).split("__")[3] in ocr:
            continue
        with open(f, newline="") as fh:
            for r in csv.DictReader(fh):
                out[(r["office"], r["district"])] += 1
    return out


def match_office(o, d, known):
    """Map an OCR office title to a known one: exact; a known title that ends
    the OCR string (junk prefix); or a close match with the same numbers."""
    if (o, d) in known:
        return o, d
    low = o.lower()
    words = {w.lower() for k in known for w in re.findall(r"[A-Za-z]{3,}", k[0])}
    ends = [k for k in known if k[1] == d and len(k[0]) >= 8 and low.endswith(k[0].lower())
            and re.findall(r"\d+", k[0]) == re.findall(r"\d+", o[-len(k[0]):])
            and not any(w.lower() in words for w in re.findall(r"[A-Za-z]{3,}", o[:len(o) - len(k[0])]))]
    if ends:
        return max(ends, key=lambda k: len(k[0]))
    best = max((k for k in known if k[1] == d), key=lambda k: sim(k[0], o), default=None)
    if best and sim(best[0], o) >= 0.9 and re.findall(r"\d+", best[0]) == re.findall(r"\d+", o):
        return best
    return o, d


def known_races_by_candidate():
    """lowercase candidate -> (office, district) for candidates who appear in
    exactly one race across the non-OCR county files."""
    import glob
    here = os.path.dirname(os.path.abspath(__file__))
    ocr = {f.split(" County")[0].replace("2026 ", "").lower().replace(" ", "_")
           for f in os.listdir(os.path.join(here, "ocr_txt", "2026_general")) if f.endswith(".ocr.txt")}
    races = defaultdict(lambda: defaultdict(set))  # cand -> race -> counties
    counties = defaultdict(set)
    for f in glob.glob(os.path.join(here, "..", "2026", "counties", "20261103__tx__general__*__precinct.csv")):
        county = os.path.basename(f).split("__")[3]
        if county in ocr:
            continue
        with open(f, newline="") as fh:
            for r in csv.DictReader(fh):
                c = r["candidate"]
                if c and c not in ("Over Votes", "Under Votes", "Write-ins") and r["office"] not in STAT_OFFICES:
                    races[c.lower()][(r["office"], r["district"])].add(county)
                    counties[(r["office"], r["district"])].add(county)
    # the candidate's dominant race (80%+ of the counties listing them), and only
    # cross-county races (3+ counties): local namesakes elsewhere don't count
    out = {}
    for c, rs in races.items():
        best = max(rs, key=lambda k: len(rs[k]))
        n = sum(len(v) for v in rs.values())
        if len(rs[best]) >= 0.8 * n and len(rs[best]) >= 3:
            out[c] = best
    return out


def known_names_map():
    """lowercase -> original spelling of candidate names in non-OCR county files."""
    import glob
    here = os.path.dirname(os.path.abspath(__file__))
    ocr = {f.split(" County")[0].replace("2026 ", "").lower().replace(" ", "_")
           for f in os.listdir(os.path.join(here, "ocr_txt", "2026_general")) if f.endswith(".ocr.txt")}
    spell = defaultdict(Counter)
    for f in glob.glob(os.path.join(here, "..", "2026", "counties", "20261103__tx__general__*__precinct.csv")):
        if os.path.basename(f).split("__")[3] in ocr:
            continue
        with open(f, newline="") as fh:
            seen = set()
            for r in csv.DictReader(fh):
                c = r["candidate"]
                if c and c not in seen and c not in ("Over Votes", "Under Votes", "Write-ins") \
                        and r["office"] not in STAT_OFFICES:
                    seen.add(c)
                    spell[c.lower()][c] += 1  # one vote per county
    return {k: v.most_common(1)[0][0] for k, v in spell.items()}


def known_names():
    """Candidate spellings from the county files not produced by OCR."""
    import glob
    names = set()
    here = os.path.dirname(os.path.abspath(__file__))
    ocr = {f.split(" County")[0].replace("2026 ", "").lower().replace(" ", "_")
           for f in os.listdir(os.path.join(here, "ocr_txt", "2026_general")) if f.endswith(".ocr.txt")}
    for f in glob.glob(os.path.join(here, "..", "2026", "counties", "20261103__tx__general__*__precinct.csv")):
        county = os.path.basename(f).split("__")[3]
        if county in ocr:
            continue
        with open(f, newline="") as fh:
            for r in csv.DictReader(fh):
                names.add(r["candidate"].lower())
    return names


def same_tail(a, b):
    """Titles ending in a one-character designator (PROPOSITION A / B) must match it."""
    ta, tb = re.findall(r"\b\w+$", a.strip(" .")), re.findall(r"\b\w+$", b.strip(" ."))
    if ta and tb and (len(ta[0]) == 1 or len(tb[0]) == 1):
        return ta[0].upper() == tb[0].upper()
    return True


def merge_map(counts, threshold, prefer=None):
    """Map each spelling to the most common spelling it closely resembles;
    spellings in `prefer` (lowercase) win over more common OCR variants."""
    order = [k for k, _ in counts.most_common()]
    if prefer:
        order.sort(key=lambda k: 0 if k.lower() in prefer else 1)
    out = {}
    canon = []
    for k in order:
        for c in canon:
            if sim(k, c) >= threshold:
                out[k] = c
                break
        else:
            canon.append(k)
            out[k] = k
    return out


METHOD_FIELDS = ("early_voting", "election_day", "absentee", "mail", "provisional", "limited")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    with open(a.file, newline="") as fh:
        rd = csv.DictReader(fh)
        fields, rows = rd.fieldnames, list(rd)
    names = [r["candidate"] for r in rows if r["office"] not in STAT_OFFICES and r["candidate"]]
    allcaps = sum(not re.search(r"[a-z]", n) for n in names) > 0.5 * max(1, len(names))
    out = []
    for r in rows:
        if r["office"] not in STAT_OFFICES:
            c = fix_label(r["candidate"])
            if c is None:
                continue
            if c not in ("Over Votes", "Under Votes", "Write-ins", "?") and c.upper() not in KEEP:
                c2, p2 = fix_name(c, r["party"])
                if not p2 and not any(good_tok(t) and len(t) > 2 for t in c2.split()) and \
                        not (allcaps and re.fullmatch(r"[A-Z .,'\"()-]{4,}", c2)):
                    print(f"  dropped junk row: {r['precinct']} {r['office']} {c!r} {r['votes']}")
                    continue
            r["candidate"] = c
            if c not in ("Over Votes", "Under Votes", "Write-ins"):
                r["candidate"], r["party"] = fix_name(c, r["party"])
            title = fix_title(r["office"])
            if title != r["office"]:
                o, d = normalize_office(title)
                r["office"], r["district"] = o, d or r["district"]
        out.append(r)
    rows = out
    changes = Counter()
    known_o = known_offices()
    for r in rows:
        if r["office"] not in STAT_OFFICES:
            r["office"], r["district"] = match_office(r["office"], r["district"], known_o)
    # snap OCR names to known spellings: known name + junk tail, or one close match
    known_all = known_names_map()
    keys = list(known_all)
    norm = lambda x: re.sub(r"[^a-z0-9 ]", "", re.sub(r"[.'`]", " ", x.lower())).split()
    snapped = {}
    for r in rows:
        c = r["candidate"]
        if r["office"] in STAT_OFFICES or c in ("Over Votes", "Under Votes", "Write-ins") or c.lower() in known_all:
            continue
        if c not in snapped:
            nc = norm(re.split(r"…|\.{3,}", c)[0])
            # a known first+last name followed by OCR junk ('Kristen Hawkins AWMM.')
            pref = [k for k in keys if len(norm(k)) >= 2 and len(k) >= 6 and nc[:len(norm(k))] == norm(k)]
            if pref:
                snapped[c] = known_all[max(pref, key=len)]
            else:
                close = [k for k in keys if sim(k, " ".join(nc)) >= 0.9]
                snapped[c] = known_all[close[0]] if len(close) == 1 else c
            if allcaps and snapped[c] != c and not re.search(r"[a-z]", c):
                snapped[c] = snapped[c].upper()  # a known spelling, in the county's all-caps style
        if snapped[c] != c:
            changes[f"candidate {c!r} -> {snapped[c]!r}"] += 1
            r["candidate"] = snapped[c]
    # a precinct's race whose candidates all belong to one other known race
    # (OCR misread 'Pl 4' as 'Pl 1', or 'Couirt'): move it there
    by_cand = known_races_by_candidate()
    names = list(by_cand)
    groups = defaultdict(list)
    for r in rows:
        if r["office"] not in STAT_OFFICES:
            groups[(r["precinct"], r["office"], r["district"])].append(r)
    taken = set(groups)
    for (p, o, d), rr in groups.items():
        votes = Counter()
        for r in rr:
            c = r["candidate"].lower()
            if c in ("over votes", "under votes", "write-ins"):
                continue
            hit = by_cand.get(c)
            if hit is None:
                close = [n for n in names if sim(n, c) >= 0.88]
                hit = by_cand[close[0]] if len(close) == 1 else None
            votes[hit] += 1
        if len(votes) == 1 and None not in votes:
            target = next(iter(votes))
            if target != (o, d) and (p, *target) not in taken:
                for r in rr:
                    r["office"], r["district"] = target
                print(f"  race reassigned by candidates: {p} {(o, d)} -> {target}")
    # precinct labels: no 'Pct'/'Precinct' prefix, no leading zeros
    for r in rows:
        p = re.sub(r"^(?:Election\s+)?(?:PCT|Pct|pct|Precinct|PRECINCT|Prec)[.#:\s]*(?=\w)", "", r["precinct"].strip())
        p = re.sub(r"\bl(?=[bcdfghjkmnpqrstvwxz][a-z])", "I", p)  # 'lredell' -> 'Iredell'
        r["precinct"] = re.sub(r"^0+(?=\d)", "", p)
    pmap = merge_map(Counter(r["precinct"] for r in rows), 0.92)
    # offices: weight by number of precincts
    office_prec = defaultdict(set)
    for r in rows:
        office_prec[(r["office"], r["district"])].add(r["precinct"])
    ocount = Counter({k: len(v) for k, v in office_prec.items()})
    omap = {}
    keys = [k for k, _ in ocount.most_common()]
    canon = []
    for k in keys:
        for c in canon:
            if k[1] == c[1] and k[0] not in STAT_OFFICES and sim(k[0], c[0]) >= 0.93 \
                    and re.findall(r"\d+", k[0]) == re.findall(r"\d+", c[0]) \
                    and same_tail(k[0], c[0]):
                omap[k] = c
                break
        else:
            canon.append(k)
            omap[k] = k
    county = rows[0]["county"] if rows else ""
    for r in rows:
        r["candidate"] = VERIFIED.get((county, r["candidate"]), r["candidate"])
    for r in rows:
        p = pmap[r["precinct"]]
        if p != r["precinct"]:
            changes[f"precinct {r['precinct']} -> {p}"] += 1
            r["precinct"] = p
        k = (r["office"], r["district"])
        if omap[k] != k:
            changes[f"office {k} -> {omap[k]}"] += 1
            r["office"], r["district"] = omap[k]
    # candidate names within race
    by_race = defaultdict(Counter)
    for r in rows:
        if r["office"] not in STAT_OFFICES:
            by_race[(r["office"], r["district"])][r["candidate"]] += 1
    known = known_names()
    cmaps = {k: merge_map(v, 0.85, known) for k, v in by_race.items()}
    party_of = defaultdict(Counter)
    for r in rows:
        if r["office"] in STAT_OFFICES:
            continue
        c = cmaps[(r["office"], r["district"])][r["candidate"]]
        if c != r["candidate"]:
            changes[f"candidate {r['candidate']!r} -> {c!r}"] += 1
            r["candidate"] = c
        if r["party"]:
            party_of[(r["office"], r["district"], c)][r["party"]] += 1
    for r in rows:  # party from the race's other precincts when OCR lost it
        k = (r["office"], r["district"], r["candidate"])
        if not r["party"] and party_of.get(k):
            r["party"] = party_of[k].most_common(1)[0][0]
    # a race listing every candidate the same k>1 times (cumulative-voting
    # breakdown, e.g. Fisher's Rotan council): the rows are shares of each
    # candidate's votes, so sum them into one row per candidate
    race_rows = defaultdict(list)
    for r in rows:
        if r["office"] not in STAT_OFFICES:
            race_rows[(r["precinct"], r["office"], r["district"])].append(r)
    merged_ids = set()
    for k, rr in race_rows.items():
        cnt = Counter(r["candidate"] for r in rr if r["candidate"] not in ("Over Votes", "Under Votes", "Write-ins"))
        n_over = sum(r["candidate"] == "Over Votes" for r in rr)
        if len(cnt) > 1 and len(set(cnt.values())) == 1 and next(iter(cnt.values())) > 1 and n_over <= 1:
            first = {}
            for r in rr:
                c = r["candidate"]
                if c not in cnt:
                    continue
                if c not in first:
                    first[c] = r
                    continue
                for f in ["votes"] + [f for f in fields if f in METHOD_FIELDS]:
                    if r.get(f) not in (None, ""):
                        first[c][f] = str(int(first[c][f] or 0) + int(r[f]))
                merged_ids.add(id(r))
            print(f"  summed repeated candidate rows (x{next(iter(cnt.values()))}): {k}")
    rows = [r for r in rows if id(r) not in merged_ids]
    # '?' rows (OCR lost the label): the one candidate of the race present in
    # other precincts but missing from this one
    cands_by_race = defaultdict(Counter)
    for r in rows:
        if r["office"] not in STAT_OFFICES and r["candidate"] != "?":
            cands_by_race[(r["office"], r["district"])][(r["party"], r["candidate"])] += 1
    for r in [r for r in rows if r["candidate"] == "?"]:
        here = {(x["party"], x["candidate"]) for x in rows if x["precinct"] == r["precinct"]
                and (x["office"], x["district"]) == (r["office"], r["district"])}
        missing = [c for c in cands_by_race[(r["office"], r["district"])] if c not in here
                   and c[1] not in ("Over Votes", "Under Votes")]
        if len(missing) == 1:
            r["party"], r["candidate"] = missing[0]
            print(f"  unlabelled row named: {r['precinct']} {r['office']} -> {missing[0][1]}")
        else:
            print(f"  UNLABELLED row dropped: {r['precinct']} {r['office']} {r['votes']} (candidates: {missing})")
    rows = [r for r in rows if r["candidate"] != "?"]
    seen, dups = set(), 0
    for r in rows:
        r.update(CELL_FIX.get((r["county"], r["precinct"], r["office"], r["candidate"]), {}))
        k = (r["precinct"], r["office"], r["district"], r["party"], r["candidate"])
        if k in seen:
            dups += 1
            print("  COLLISION", k)
        seen.add(k)
    for c, n in sorted(changes.items()):
        print(f"  {n:4d} {c}")
    print(f"{os.path.basename(a.file)}: {len(rows)} rows, {dups} collisions")
    # a method column filled only on statistics rows (OCR cut it off the vote rows) is dropped
    for f in [f for f in fields if f in METHOD_FIELDS]:
        if not any(r.get(f) not in (None, "") for r in rows if r["office"] not in STAT_OFFICES):
            print(f"  dropped column {f} (only on statistics rows)")
            fields = [x for x in fields if x != f]
            for r in rows:
                r.pop(f, None)
    if not a.dry_run and not dups:
        with open(a.file, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    main()
