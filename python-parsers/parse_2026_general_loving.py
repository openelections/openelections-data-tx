#!/usr/bin/env python3
"""Parse OCR text (ocr_2026.py, DESKEW=1 ABS_COLS=1 --formfeed) of Loving
County's hand-tallied return sheets for the November 3, 2026 general election.

Each two-page sheet covers one precinct and one voting method ('EARLY VOTING',
'ELECTION DAY' or 'MAIL IN - RETURN SHEET') and lists '<candidate>  <office>
<votes>'. The sheets are summed into one row per precinct and candidate.

Usage:
  uv run python3 python-parsers/parse_2026_general_loving.py FILE.ocr.txt
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, write_rows  # noqa: E402

SHEET = {"EARLY": "early_voting", "ELECTION": "election_day", "MAIL": "absentee"}
# sheets whose precinct cell OCR missed (page 9 follows the four early sheets)
PRECINCT_FIX = {9: "1"}
OFFICE_FIX = [(r"\b15t?h?\b", "15th"), (r"UNITED\s*STATES\s*SENATOR", "United States Senator"),
              (r"U\.?\s*S\.?\s*REPRESENTATIVE\s*DISTRICT\s*", "United States Representative, District "),
              (r"Criminal Appeal,", "Criminal Appeals,"),
              (r"^Chief (?=Justice, 15th.*Place)", ""),  # the sheets say 'Chief Justice' for Places 2 and 3 too
              (r"^Justice Supreme", "Justice, Supreme")]
# votes read from the page image where OCR misread or missed them: (page, candidate) -> votes
ONES = {11: ["Mayes Middleton", "James P. Sullivan", "Chari Kelly", "Kyle Hawkins", "Kristen Hawkins",
             "Brett Busby", "Gisela D. Triana", "Thomas Smith", "Okey Anyiam", "Kevin Patrick Yeary",
             "Audra Riley", "Kevin Sparks"],
        12: ["Scott Brister", "Jerry Zimmerer"],
        15: ["Nathan Johnson", "Kristen Hawkins", "Gisela D. Triana", "Holly Taylor"],
        17: ["Dan Patrick", "Brett Busby"]}
VOTES_FIX = {(p, n): "1" for p, names in ONES.items() for n in names}
VOTES_FIX[(18, "Angela Medlin")] = "0"  # cell left blank on the mail-in sheet


def main():
    data, order = {}, []
    precinct = method = None
    with open(sys.argv[1]) as fh:
        pages = fh.read().split("\f")
    for pno, page in enumerate(pages, 1):
        m = re.search(r"\b(EARLY|ELECTION|MAIL)\b[^\n]*RETURN SHEET", page)
        if m:
            method = SHEET[m.group(1)]
            p = re.search(r"^\s*(\d)\s+Loving County", page, re.M)
            precinct = p.group(1) if p else PRECINCT_FIX[pno]
        for ln in page.splitlines():
            r = re.match(r"^\s*(\S.*?)\s{3,}(\S.*?)(?:\s{3,}(\S+))?\s*$", ln)
            if not r or not re.search(r"(?i)senator|representative|governor|attorney gen|compt|commissioner|"
                                      r"justice|judge,|county judge|clerk|treasurer", r.group(2)):
                continue
            name, office, v = r.groups()
            name = re.sub(r"\.(?=[A-Z][a-z])", ". ", name.replace("“", '"').replace("”", '"'))
            name = re.sub(r'(?<=")(?=[A-Z][a-z]+$)', " ", name) if name.count('"') == 2 else name
            name = {"Bradford\"Brad\"Hall": 'Bradford "Brad" Hall', 'Bradford "Brad"Hall': 'Bradford "Brad" Hall',
                    'Bradford"Brad" Hall': 'Bradford "Brad" Hall'}.get(name, name)
            for pat, rep in OFFICE_FIX:
                office = re.sub(pat, rep, office, flags=re.I)
            v = VOTES_FIX.get((pno, name), v)
            if v is None or not re.fullmatch(r"\d+", str(v)):
                print(f"  UNREAD page {pno} precinct {precinct} {method}: {name} | {office} | {v}")
                continue
            office, district = normalize_office(office)
            if (office, district) == ("Justice, Supreme Court", "Place 2"):  # the sheet omits it
                office += ", Unexpired Term"
            k = (precinct, office, district, name)
            if k not in data:
                order.append(k)
                data[k] = dict(absentee=0, early_voting=0, election_day=0)
            data[k][method] += int(v)
    order.sort(key=lambda k: k[0])
    rows = [dict(precinct=p, office=o, district=d, party="", candidate=c, votes=sum(data[(p, o, d, c)].values()),
                 **data[(p, o, d, c)]) for p, o, d, c in order]
    path, n = write_rows("Loving", rows)
    print(f"Loving: {n} rows -> {path}")


if __name__ == "__main__":
    main()
