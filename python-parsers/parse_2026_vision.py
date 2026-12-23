"""Load a 2026 county report transcribed from its scanned page images.

Transcriptions live in vision_txt/. Layout of a file:

    county NAME
    election general|primary
    cols T A E D            columns of each value group (T total, A absentee,
                            E early voting, D election day), as printed
    race CODE TITLE | PARTY Name | ...   (W Name = write-in, - Name = no party)
                            (title may end in [N]: vote for N)
    order CODE CODE ...     races every precinct has, in report order
    order:R CODE CODE ...   the same for one party's ballot (primary)
    # PRECINCT [@R] [reg=N] v v v v     starts a precinct; ballots cast, same cols
    v v v v, v v v v; U v v v v; O v v v v     one race per line, in order
                            z = all zeros; write-ins left off the end of a
                            line and O next to a given U are zero too
                            "; P" at the end: only part of the precinct votes
    CODE: v v v v, ...      a race only some precincts have
    -                       a race in `order` this precinct does not have

Statewide races of the general are predefined (GENERAL). Checks: total = sum of
vote types; when undervotes are given, candidates + under + over = ballots
cast; otherwise candidates may not exceed ballots cast.

Usage: uv run python3 python-parsers/parse_2026_vision.py vision_txt/FILE.txt [-o OUT]
"""
import argparse
import re

GENERAL = """
SEN U.S. Senator | REP Ken Paxton | DEM James Talarico | LIB Ted Brown
GOV Governor | REP Greg Abbott | DEM Gina Hinojosa | LIB Pat Dixon
LTG Lieutenant Governor | REP Dan Patrick | DEM Vikki Goodwin | LIB Anthony Cristo | GRN Kevin McCormick
AG Attorney General | REP Mayes Middleton | DEM Nathan Johnson | LIB Tom Oxford
CPA Comptroller of Public Accounts | REP Don Huffines | DEM Sarah Eckhardt | LIB V. Alonzo Echavarria-Garza | GRN Shehla Faizi
GLO Commissioner of the General Land Office | REP Dawn Buckingham | DEM Benjamin Flores | LIB Neill Snider
AGR Commissioner of Agriculture | REP Nate Sheets | DEM Clayton Tucker | LIB Austin R. Kelly
RRC Railroad Commissioner | REP Bo French | DEM Jon Rosenthal | LIB Arthur DiBianca
SCC Chief Justice, Supreme Court | REP Jimmy Blacklock | DEM Maggie Ellis
SC2 Justice, Supreme Court, Place 2, Unexpired Term | REP James P. Sullivan | DEM Chari Kelly
SC7 Justice, Supreme Court, Place 7 | REP Kyle Hawkins | DEM Kristen Hawkins
SC8 Justice, Supreme Court, Place 8 | REP Brett Busby | DEM Gisela D. Triana
CCA3 Judge, Court of Criminal Appeals, Place 3 | REP Thomas Smith | DEM Okey Anyiam | LIB Mark Ash
CCA4 Judge, Court of Criminal Appeals, Place 4 | REP Kevin Patrick Yeary | DEM Audra Riley
CCA9 Judge, Court of Criminal Appeals, Place 9 | REP John Messinger | DEM Holly Taylor
A15C Chief Justice, 15th Court of Appeals District | REP Scott Brister | DEM Jerry Zimmerer
A15P2 Justice, 15th Court of Appeals District, Place 2 | REP Scott K. Field | DEM Tom Baker
A15P3 Justice, 15th Court of Appeals District, Place 3 | REP April Farris | DEM Marc M. Meyer
"""
FIELD = {"T": "votes", "A": "absentee", "E": "early_voting", "D": "election_day"}


def race_def(s):
    code, rest = s.split(None, 1)
    title, *cands = [c.strip() for c in rest.split("|")]
    return code, (title, [tuple(c.split(None, 1)) for c in cands])


def load(path):
    races, order, ballots_of, cols, meta = {}, [], {}, None, {}
    precincts = []
    for n, line in enumerate(open(path, encoding="utf-8"), 1):
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        word, _, rest = line.partition(" ")
        if word in ("county", "election"):
            meta[word] = rest
            if rest == "general":
                races.update(race_def(x) for x in GENERAL.strip().splitlines())
        elif word == "cols":
            cols = rest.split()
        elif word == "race":
            code, r = race_def(rest)
            races[code] = r
        elif word == "add":  # extra candidates on a predefined race
            code, (_, extra) = race_def(rest.replace(" |", " x |", 1))
            races[code] = (races[code][0], races[code][1] + extra)
        elif word == "order":
            order += rest.split()
        elif word.startswith("order:"):  # one party's ballot: "order:R ...", used by "# PRECINCT @R"
            ballots_of.setdefault(word[6:], []).extend(rest.split())
        elif word == "#":
            m = re.match(r"(.+?)(?:\s+reg=(\d+))?((?:\s+\d+){%d})?$" % len(cols), rest)
            ballots = [int(x) for x in m[3].split()] if m[3] else None
            name, _, which = m[1].partition(" @")
            precincts.append([name, int(m[2]) if m[2] else None, ballots, [],
                              iter(ballots_of[which] if which else order)])
        else:
            p = precincts[-1]
            m = re.match(r"([A-Z][A-Z0-9]+):\s*(.*)", line)
            code, vals = (m[1], m[2]) if m else (next(p[4], None), line)
            if code is None:
                raise SystemExit(f"{path}:{n}: more rows than races in `order` for {p[0]}")
            if vals != "-":
                p[3].append((n, code, vals))
    return meta, races, cols, precincts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("-o", "--out")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    meta, races, cols, precincts = load(a.src)
    general = meta["election"] == "general"
    rows, bad = [], []

    def group(text, where):
        v = [0] * len(cols) if text.strip() == "z" else [int(x) for x in text.split()]
        if len(v) != len(cols):
            bad.append(f"{where}: {len(v)} values: {text}")
            return None
        if len(cols) > 1 and "T" in cols and v[cols.index("T")] * 2 != sum(v):
            bad.append(f"{where}: total is not the sum: {text}")
        return v

    def rec(prec, office, district, party, name, v):
        r = dict(precinct=prec, office=office, district=district, party=party, candidate=name)
        r.update({FIELD[c]: x for c, x in zip(cols, v)})
        r.setdefault("votes", sum(v))
        rows.append(r)

    if general:
        from general_2026 import normalize_office
    else:
        from helpers_2026 import normalize_office
    for prec, reg, ballots, lines, left in precincts:
        rest = list(left)
        if rest:
            bad.append(f"precinct {prec}: no rows for {rest}")
        if general and reg is not None:
            rows.append(dict(precinct=prec, office="Registered Voters", district="", party="", candidate="", votes=reg))
        if ballots and len(cols) > 1 and "T" in cols and ballots[0] * 2 != sum(ballots):
            bad.append(f"precinct {prec}: ballots do not add up {ballots}")
        if general and ballots:
            rec(prec, "Ballots Cast", "", "", "", ballots)
        for n, code, text in lines:
            title, cands = races[code]
            m = re.match(r"(.*)\[(\d+)\]$", title)
            title, seats = (m[1].strip(), int(m[2])) if m else (title, 1)
            parts = [x.strip() for x in text.split(";")]
            where = f"line {n} pct {prec} {code}"
            groups = [group(g, where) for g in parts[0].split(",")]
            groups += [[0] * len(cols) for party, _ in cands[len(groups):] if party == "W"]
            if len(groups) != len(cands):
                bad.append(f"{where}: {len(groups)} groups for {len(cands)} candidates")
                continue
            extra = {}
            partial = "P" in parts  # contest covers part of the precinct
            parts = [x for x in parts if x != "P"]
            for x in parts[1:]:
                k, _, v = x.partition(" ")
                extra[k] = group(v, where)
            if "U" in extra:
                extra.setdefault("O", [0] * len(cols))
            if None in groups or None in extra.values():
                continue
            office, district = normalize_office(title)
            tot = [sum(g[i] for g in groups) + sum(e[i] for e in extra.values()) for i in range(len(cols))]
            if ballots:
                if "U" in extra and not partial and tot != [b * seats for b in ballots]:
                    bad.append(f"{where}: adds to {tot}, ballots {ballots}")
                elif any(t > b * seats for t, b in zip(tot, ballots)):
                    bad.append(f"{where}: {tot} exceeds ballots {ballots}")
            for (party, name), g in zip(cands, groups):
                if party == "-":
                    party = ""
                if party == "W":
                    party, name = "", name if name == "Write-ins" else name + " (W)"
                rec(prec, office, district, party, name, g)
            if general:
                for k, name in (("O", "Over Votes"), ("U", "Under Votes")):
                    if k in extra:
                        rec(prec, office, district, "", name, extra[k])
    for b in bad:
        print("  CHECK", b)
    if general:
        from general_2026 import write_rows
        path, n = write_rows(meta["county"], rows, a.out)
    else:
        from helpers_2026 import write_county_csv
        fields = ["county", "precinct", "office", "district", "party", "candidate", "votes"]
        fields += [FIELD[c] for c in "AED" if c in cols]
        for r in rows:
            r["district"] = r["district"] or ""
        write_county_csv(a.out, meta["county"], rows, fields)
        path, n = a.out, len(rows)
    print(f"{meta['county']}: {len(precincts)} precincts, {n} rows, {len(bad)} to check -> {path}")


if __name__ == "__main__":
    main()
