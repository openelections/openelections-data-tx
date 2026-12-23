"""Shared helpers for the November 3, 2026 Texas general election precinct parsers.

Output conventions (following the 2024 general precinct files):
  * one row per precinct/office/candidate, plus per-race 'Over Votes' and
    'Under Votes' rows (candidate column) and per-precinct 'Registered Voters'
    and 'Ballots Cast' rows (office column) when the source reports them;
  * vote-method breakdown columns only when present in the source;
  * candidate names kept as printed in the source;
  * standard titles for federal, statewide and legislative offices, other
    titles kept as printed (minus 'Vote for' qualifiers).
"""

import csv
import os
import re

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "2026", "counties")

BASE_FIELDS = ["county", "precinct", "office", "district", "party", "candidate", "votes"]
METHOD_FIELDS = ["absentee", "mail", "early_voting", "election_day", "provisional", "limited"]

PARTIES = {"REP", "DEM", "LIB", "GRN", "IND", "NON", "CON", "NPA", "W/I"}
PARTY_WORDS = {"REPUBLICAN": "REP", "DEMOCRATIC": "DEM", "DEMOCRAT": "DEM",
               "LIBERTARIAN": "LIB", "GREEN": "GRN", "INDEPENDENT": "IND",
               "REP": "REP", "DEM": "DEM", "LIB": "LIB", "GRN": "GRN", "GRE": "GRN",
               "IND": "IND", "R": "REP", "D": "DEM", "L": "LIB", "G": "GRN"}


def out_path(county):
    slug = re.sub(r"[^a-z]+", "_", county.lower()).strip("_")
    return os.path.join(OUT_DIR, f"20261103__tx__general__{slug}__precinct.csv")


def _ord(n):
    return n


def _place(u):
    m = re.search(r"\bPLACE\s*(?:NO\.?\s*)?(\d+)", u) or re.search(r"\bPL\.?\s*(\d+)", u)
    if not m:
        return ""
    return f"Place {m.group(1)}"


def _trailing_place(u):
    m = re.search(r"(?:COURT|APPEALS)\s*,?\s*(?:P\.?|#)?\s*(\d+)\b", u)
    return f"Place {m.group(1)}" if m else ""


def _district(u):
    m = re.search(r"DIST(?:RICT|\.)?\s*(?:NO\.?|#)?\s*(\d+)", u)
    if m:
        return m.group(1)
    m = re.search(r"\b(\d+)(?:ST|ND|RD|TH)?\s+(?:CONGRESSIONAL|SENATORIAL|LEGISLATIVE)", u)
    if m:
        return m.group(1)
    m = re.search(r"(\d+)\s*$", u)
    return m.group(1) if m else ""


def clean_title(title):
    t = re.sub(r"\s+", " ", title).strip()
    t = re.sub(r"\s*[-–]?\s*\(?\s*vote for\b.*$", "", t, flags=re.I)
    t = re.sub(r"\s*[-–]\s*(?:none or one|vote.*)$", "", t, flags=re.I)
    return t.strip(" -,")


ABBREV = [
    (r"\bP[Il]\.?\s*(?=\d)", "Place "),  # 'Pl 3' (OCR: 'PI 3', 'PI3')
    (r"(?<=, )P1\s+(?=\d+$)", "Place "),  # OCR 'P1 3' at the end of a title
    (r"\bCt\.? of App\.? Dist\b\.?", "Court of Appeals District"),
    (r"\bCt\.? of Crim\.? App\b\.?", "Court of Criminal Appeals"),
    (r"\bState BoE\b", "State Board of Education"),
    (r"\bJOP\b", "Justice of the Peace"),
    (r"\bUnexp\b\.?", "Unexpired Term"),
    (r"\bPct\.?\s*(?=\d)", "Precinct "),
    (r"\bDist\b\.?(?=\s*\d)", "District"),
    (r",(?=\S)", ", "),
    # Court of Appeals titles: 'Place No. 3' -> 'Place 3'; 'Distrcit'; a missing 'District';
    # '- Unexpired Term' / ' Unexpired Term' -> ', Unexpired Term'
    (r"\bPlace\s+No\.?\s*(?=\d)", "Place "),
    (r"(?<=Court of Appeals )Distrcit\b", "District"),
    (r"(?<=\d(?:st|nd|rd|th) Court of Appeals),", " District,"),
    (r"(?<=Court of Appeals District, Place )(\d+)\s*(?:-\s*|,\s*)?Unexpired Term", r"\1, Unexpired Term"),
]


def expand_abbrev(t):
    for pat, rep in ABBREV:
        t = re.sub(pat, rep, t)
    return re.sub(r"\s+", " ", t).strip()


def normalize_office(title):
    """Return (office, district) for a race title. Unexpired-term races get
    ', Unexpired Term' appended to the standard office name."""
    t = expand_abbrev(clean_title(title))
    o, d = _normalize_office(t)
    if o != t and re.search(r"\bUNEX", t, re.I):
        o += ", Unexpired Term"
    return o, d


def _normalize_office(t):
    u = t.upper().replace("U. S.", "U.S.")
    u = re.sub(r"\s+", " ", u)
    u = re.sub(r"^(TEXAS|STATE OF TEXAS) (?=GOVERNOR|LIEUTENANT|ATTORNEY|COMPTROLLER)", "", u)
    if re.search(r"\b(U\.?S\.?|UNITED STATES|US)\s+SENAT", u):
        return "U.S. Senate", ""
    if re.search(r"\b(U\.?S\.?|UNITED STATES|US)\s+(REPRESENTATIVE|REP\b|HOUSE|CONGRESS)", u) or u.startswith("CONGRESS"):
        return "U.S. House", _district(u)
    if re.match(r"^LIEUTENANT GOVERNOR|^LT\.? GOVERNOR", u):
        return "Lieutenant Governor", ""
    if re.match(r"^GOVERNOR", u):
        return "Governor", ""
    if re.match(r"^ATTORNEY GENERAL", u):
        return "Attorney General", ""
    if re.match(r"^COMPTROLLER", u):
        return "Comptroller of Public Accounts", ""
    if "LAND OFFICE" in u or re.search(r"LAND COMM", u):
        return "Commissioner of the General Land Office", ""
    if re.search(r"COMM\w*\.? OF AG(RICULTURE|\.)?\b|AGRICULTURE COMM|^AG(RICULTURE)? COMMISSIONER", u):
        return "Commissioner of Agriculture", ""
    if re.match(r"^(RAILROAD|RR\.?) COMM", u):
        return "Railroad Commissioner", ""
    if re.search(r"\bSUP(REME|\.)?\s*(COURT|CT)\b", u):
        if "CHIEF" in u:
            return "Chief Justice, Supreme Court", ""
        return "Justice, Supreme Court", _place(u) or _trailing_place(u)
    if "CRIMINAL APPEALS" in u or re.search(r"CRIM\.? APP", u):
        if "PRESIDING" in u:
            return "Presiding Judge, Court of Criminal Appeals", ""
        return "Judge, Court of Criminal Appeals", _place(u) or _trailing_place(u)
    if re.search(r"BOARD OF EDU|\bS?BOE\b|\bST\.? BD\.? OF ED", u):
        return "State Board of Education", _district(u)
    if re.search(r"\b(STATE|ST\.?) SEN(ATOR|ATE|\.|\b)", u):
        return "State Senate", _district(u)
    if re.search(r"\b(STATE|ST\.?) ?REP(RESENTATIVE|\.|\b)|\bSTATE HOUSE", u):
        return "State House", _district(u)
    return t, ""


def party_code(p):
    p = (p or "").strip().upper().strip("()")
    return PARTY_WORDS.get(p, p if p in PARTIES else p)


def to_int(s):
    s = str(s).strip().replace(",", "")
    if s in ("", "-"):
        return 0
    return int(s)


# Candidate-name repairs: OCR/text-layer junk glued to Smith County names and
# misspellings that disagree with the SOS canvass (and the other counties).
_NAME_JUNK = re.compile(r"\s+(?:[\d,]+\s+[\d.]+%.*|Total Votes Cast)$", re.I)
_NAME_FIXES = {
    "SHEHIA FAIZI": "SHEHLA FAIZI",
    "SCOTT GOLEMAN": "SCOTT GOLEMON",
    "DON HUFFINESS": "DON HUFFINES",
    "AUSTIN R. KELLEY": "AUSTIN R. KELLY",
    "RILEY RODRIGUEZ": "RILEY RODRIQUEZ",
    "V. ALONZO": "V. ALONZO ECHAVARRIA-GARZA",
    "ECHAVARRIA-GARZA SHEHLA FAIZI": "SHEHLA FAIZI",
}


def clean_candidate(name):
    name = re.sub(r"\s+", " ", _NAME_JUNK.sub("", name or ""))
    fixed = _NAME_FIXES.get(name.strip().upper())
    if fixed:
        name = fixed.title() if name.strip() != name.strip().upper() else fixed
        name = name.replace("Echavarria-Garza", "Echavarria-Garza")
    return name


def write_rows(county, rows, path=None):
    """Write rows (dicts) for a county; method columns included only if any row
    carries a value for them."""
    path = path or out_path(county)
    present = [m for m in METHOD_FIELDS if any(r.get(m) not in (None, "") for r in rows)]
    fields = BASE_FIELDS + present
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            rec = {k: r.get(k, "") for k in fields}
            rec["county"] = county
            rec["candidate"] = clean_candidate(rec["candidate"])
            if rec["district"] in (None,):
                rec["district"] = ""
            w.writerow(rec)
    return path, len(rows)


def check_rows(rows, label=""):
    """Internal consistency: method columns sum to votes where all present."""
    bad = 0
    for r in rows:
        ms = [r.get(m) for m in METHOD_FIELDS if r.get(m) not in (None, "")]
        if ms and r.get("votes") not in (None, "") and sum(int(x) for x in ms) != int(r["votes"]):
            bad += 1
            if bad <= 5:
                print(f"  [{label}] sum mismatch: {r}")
    return bad


def drop_empty_races(rows):
    """Drop a precinct's rows for a race with no votes at all there (race not on
    that precinct's ballot, but printed with zeros by a county-wide table)."""
    tot = {}
    for r in rows:
        if r["office"] in ("Registered Voters", "Ballots Cast"):
            continue
        k = (r["precinct"], r["office"], r["district"])
        tot[k] = tot.get(k, 0) + int(r["votes"] or 0)
    return [r for r in rows if r["office"] in ("Registered Voters", "Ballots Cast")
            or tot[(r["precinct"], r["office"], r["district"])] > 0]
