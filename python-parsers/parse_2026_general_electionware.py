#!/usr/bin/env python3
"""Parse Electionware (JasperReports) per-precinct 'Summary Results Report'
PDFs for the November 3, 2026 Texas general election.

Each page starts with a 2-3 line report header ending in the election-date line,
then the precinct label. A precinct's first page may carry a Statistics block
('Registered Voters - Total', 'Ballots Cast - Total ...'). Each race is a title
(possibly wrapped) followed by 'Vote For N', a (wrapped) column header naming
TOTAL [VOTE %] and the vote-method columns, candidate rows ('[REP |DEM |...]
name  n [pct%] n n n'), optional 'Write-In Totals' / 'Write-In: ...' / 'Not
Assigned' rows, and optional 'Total Votes Cast' / 'Overvotes' / 'Undervotes' /
'Contest Totals' rows.

Write-ins are reported as a single 'Write-ins' row (from 'Write-In Totals');
the individual 'Write-In:' and 'Not Assigned' rows are skipped.

Usage:
  uv run python3 python-parsers/parse_2026_general_electionware.py -c COUNTY SOURCE.pdf [...]
"""

import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_2026 import normalize_office, party_code, to_int, write_rows, check_rows  # noqa: E402
from helpers_2026 import precinct_name  # noqa: E402

NUM = r"(?:\d[\d,]*|\d+(?:\.\d+)?%)"
DATA_RE = re.compile(rf"^(.*?\S)?\s{{2,}}({NUM}(?:\s+{NUM})*)\s*$")
DATE_RE = re.compile(r"^\s*[^\w\s]*\s*(?:[A-Z][A-Za-z0-9 ]*EL[EI]CT[I1l]ON\s+)?(?:November|NOVEMBER|Nov)[.\s]*0?[34]\s*[,.]?\s*2026\b")
VOTE_FOR_RE = re.compile(r"^\s*[^\w\s]*\s*[vy][aeoc]te\W*f[oa0]r[\s.:,]*(?:[\dlI]+|T\b)", re.I)  # OCR: "Vate For", "Vote Far", "Vote For1"
WATERMARK_RE = re.compile(r"Collin County Seal|Watermark Seal for Collin County\.|Collin County Government")
FOOTER_RE = re.compile(r"(Last Updated: |Precinct Summary\s*-|Report generated with|Page \d+ of \d+|Electionware)", re.I)
PARTY_RE = re.compile(r"^(REP|DEM|LIB|GRN|IND|NON)\s+(.+)$")
HEADER_WORDS = {"TOTAL", "VOTE", "%", "ABSENTEE", "EARLY", "VOTING", "ELECTION", "DAY",
                "BALLOT", "BY", "MAIL", "PROVISIONAL", "LIMITED", "STATISTICS", "IN", "PERSON"}
WORD_FIELD = {"TOTAL": "total", "VOTE": "pct", "%": "pct", "ABSENTEE": "absentee",
              "BALLOT": "absentee", "MAIL": "absentee", "EARLY": "early_voting",
              "ELECTION": "election_day", "DAY": "election_day", "PROVISIONAL": "provisional",
              "LIMITED": "limited"}


OCR_MODE = False


def hdr_word(t):
    """Header word for token t; in OCR text, also near misses ('Absenlee')."""
    u = t.upper()
    if OCR_MODE and u not in HEADER_WORDS:
        u = u.strip(".,\"':;")
    if u in HEADER_WORDS or not OCR_MODE or len(u) < 3:
        return u
    from difflib import get_close_matches
    m = get_close_matches(u, HEADER_WORDS, n=1, cutoff=0.7)
    return m[0] if m else u


def is_header_line(s):
    toks = [hdr_word(t) for t in s.replace("%", " % ").split()]
    return bool(toks) and all(t in HEADER_WORDS for t in toks) and any(
        t in ("TOTAL", "ABSENTEE", "EARLY", "ELECTION", "DAY", "MAIL", "VOTE") for t in toks)


def header_cols(lines):
    """[(center column, field)] for the value columns named in header lines."""
    cols = []
    for ln in lines:
        for m in re.finditer(r"\S+", ln):
            f = WORD_FIELD.get(hdr_word(m.group(0)))
            if f and f != "pct":
                cols.append(((m.start() + m.end()) / 2, f))
    cols.sort()
    out = []
    for x, f in cols:
        if any(g == f for _, g in out):
            continue
        out.append((x, f))
    return out


LEARNED = {}  # field -> right-edge columns of values in well-formed OCR rows


def learn_edges(s, fields):
    toks = [m for m in re.finditer(r"\S+", s)]
    nums = [m for m in toks if re.fullmatch(r"\d[\d,]*", m.group(0))][-len(fields):]
    if len(nums) == len(fields):
        for m, f in zip(nums, fields):
            LEARNED.setdefault(f, []).append(m.end())


# digits OCR confuses with each other
CONFUSE = {"1": "74", "7": "1", "4": "1", "0": "869", "8": "0369", "3": "8", "5": "6", "6": "580",
           "9": "08", "2": "7"}
SUMMARY_LABELS = ["Total Votes Cast", "Contest Totals", "Overvotes", "Undervotes", "Not Assigned",
                  "Write-In Totals", "Registered Voters - Total", "Ballots Cast - Total", "Ballots Cast - Blank"]


def ocr_label(label):
    """Map an OCR-misread summary label ('Contest Totais', 'Qvervotes') to its
    true spelling; other labels are returned unchanged."""
    from difflib import SequenceMatcher
    low = re.sub(r"\s+", " ", label.strip().lower())
    if re.match(r"^(rep|dem|lib|grn|ind)\b", low) or low.startswith("write-in:"):
        return label
    best = max(SUMMARY_LABELS, key=lambda t: SequenceMatcher(None, low, t.lower()).ratio())
    if SequenceMatcher(None, low, best.lower()).ratio() >= 0.8:
        return best
    return label


def ocr_repair(s, cols, fields):
    """Re-read an OCR data row by position: numbers go to the nearest column
    (learned value edges, else header centers), tokens with letters in the
    value area are dropped, competing tokens for one column are resolved by the
    total = sum-of-methods identity, and one missing value is filled from it.
    Overvotes/Undervotes rows with a 0 total are all zeros. Returns (label,
    values in `fields` order) or None."""
    import itertools
    if not cols or "total" not in fields:
        return None
    start = min(x for x, _ in cols) - 10
    edges = {f: sorted(LEARNED[f])[len(LEARNED[f]) // 2] for f in fields
             if len(LEARNED.get(f, [])) >= 5}
    label, cands = [], {}
    for m in re.finditer(r"\S+", s):
        t = m.group(0)
        if m.start() < start:
            label.append(t)
            continue
        if not re.fullmatch(r"\d[\d,]*", t):
            continue
        if len(edges) == len(fields):
            f, d = min(((f, abs(e - m.end())) for f, e in edges.items()), key=lambda t: t[1])
            ok = d <= 5
        else:
            c = (m.start() + m.end()) / 2
            x, f = min(cols, key=lambda xf: abs(xf[0] - c))
            ok = abs(x - c) <= 14
        if ok:
            cands.setdefault(f, []).append(int(t.replace(",", "")))
    label = " ".join(label)
    methods = [f for f in fields if f != "total"]
    if re.match(r"^(over|under)\s*votes", label, re.I) and cands.get("total") == [0]:
        return label, [0 for _ in fields]
    keys = list(cands)
    good = []
    for combo in itertools.product(*(cands[k] for k in keys)):
        vals = dict(zip(keys, combo))
        missing = [f for f in fields if f not in vals]
        if len(missing) > 1:
            continue
        if missing == ["total"]:
            if not methods:
                continue  # nothing to rebuild a lone total from
            vals["total"] = sum(vals[f] for f in methods)
        elif missing:
            v = vals["total"] - sum(vals[f] for f in methods if f in vals)
            if v < 0:
                continue
            vals[missing[0]] = v
        if methods and vals["total"] != sum(vals[f] for f in methods):
            continue
        good.append(tuple(vals[f] for f in fields))
    if len(set(good)) != 1:
        return None
    return label, list(good[0])


def methods_from_header(lines):
    """Ordered list of column fields (total, pct, methods) from header lines,
    using each word's horizontal center."""
    cols = []
    for ln in lines:
        for m in re.finditer(r"\S+", ln):
            w = hdr_word(m.group(0))
            f = WORD_FIELD.get(w)
            if f:
                cols.append(((m.start() + m.end()) / 2, f))
    cols.sort()
    out = []
    for x, f in cols:
        if out and out[-1][1] == f and x - out[-1][0] < 25:
            continue
        if f == "early_voting" and out and out[-1][1] == "absentee" and False:
            continue
        out.append((x, f))
    fields = [f for _, f in out]
    # collapse repeats that are far apart but the same column type
    dedup = []
    for f in fields:
        if f in dedup and f != "pct":
            continue
        dedup.append(f)
    return [f for f in dedup if f != "pct"]


def rebuilt_pages(pdf):
    """Layout text rebuilt from characters in content-stream order, for reports
    (Smith County) whose cells are drawn as overlapping text runs ('1,' then
    '459' starting at the same x): x-sorting scrambles them, stream order
    gives '1,459'. Chars are grouped into rows by vertical midpoint; within a
    row, consecutive chars stay in one cell unless the next starts more than
    3.5pt right of the previous char (or left of the cell's start)."""
    import pdfplumber
    out = []
    with pdfplumber.open(pdf) as doc:
        for page in doc.pages:
            rows = []
            for idx, c in enumerate(page.chars):
                mid = (c["top"] + c["bottom"]) / 2
                for r in rows:
                    if abs(r[0] - mid) <= 4:
                        r[1].append((idx, c))
                        break
                else:
                    rows.append([mid, [(idx, c)]])
            lines = []
            for mid, cs in sorted(rows, key=lambda r: r[0]):
                cs.sort(key=lambda t: t[0])
                cells = []
                for _, c in cs:
                    if c["text"] == " ":
                        continue
                    cur = cells[-1] if cells else None
                    if cur and cur["x0"] - 1 <= c["x0"] <= cur["prev"] + 3.5:
                        if c["x0"] - cur["prev"] > 1.2:
                            cur["text"] += " "
                        cur["text"] += c["text"]
                        cur["prev"] = c["x1"]
                        cur["chars"].append(c)
                    else:
                        cells.append(dict(x0=c["x0"], prev=c["x1"], text=c["text"], chars=[c]))
                for cell in cells:
                    if cell["x0"] > 170 and re.search(r"\d", cell["text"]):
                        # numeric region of an OCR text layer: drop stray marks
                        t = cell["text"].replace("\u00b0/0", "%").replace("\u00b0/o", "%")
                        t = re.sub(r"(?<=\d)[Oo]|[Oo](?=[\d.,])", "0", t)
                        t = re.sub(r"[^\d,.%]", "", t).strip(",.")
                        first = next((ch for ch in cell["chars"] if ch["text"].isdigit()), None)
                        if first is not None:
                            cell["x0"] = first["x0"]
                        cell["text"] = t
                line, right = "", None
                cells = [c for c in cells if re.search(r"[A-Za-z0-9]", c["text"])]
                for cell in sorted(cells, key=lambda d: d["x0"]):
                    text = re.sub(r"%\S+$", "%", cell["text"].replace("\u2022", ""))
                    col = int(cell["x0"] / 4.2)
                    if right is not None and cell["x0"] - right < 8:
                        line += " "  # word gap, same cell group
                    elif len(line) < col:
                        line += " " * (col - len(line))
                    elif line:
                        line += "  "
                    line += text
                    right = cell["prev"]
                line = re.sub(r"Write\s*-\s*In", "Write-In", repair_line(line))
                norm = " ".join(line.split())
                if norm in TEXT_FIXES:
                    line = line[:len(line) - len(line.lstrip())] + TEXT_FIXES[norm]
                lines.append(line)
            out.append("\n".join(lines))
    return out


# Values missing from the Smith County OCR text layer, read from the page images
# (lines are whitespace-normalized; replacements keep column spacing).
TEXT_FIXES = {
    # precinct 315, Attorney General
    "DEM Nathan Johnson 115 76.67%":
        "DEM Nathan Johnson                      115   76.67%                   1       90        24",
    "LIB Tom Oxford 1 0.67%":
        "LIB Tom Oxford                            1    0.67%                   0        1         0",
    # precinct 200, US Representative District 1
    "DEM Yolanda R. Prince":
        "DEM Yolanda R. Prince                    93   70.45%                   1       59        33",
    # precinct 212: absentee ballots cast read as "01" (US Senate absentee votes sum to 101)
    "Ballots Cast - Total 2,332 01 1,727 504":
        "Ballots Cast - Total                 2,332      101     1,727      504",
}

# right edges (text columns) of TOTAL, VOTE %, Absentee, Early Voting, Election
# Day values in the rebuilt Smith County text
EDGES = {47: "t", 56: "p", 76: "a", 85: "e", 95: "d"}


def repair_line(line):
    """Fill one OCR-dropped value in a contest row from total = absentee +
    early + election day, assigning values to columns by their right edge."""
    toks = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"\S+", line)]
    first = None
    vals = {}
    for k in range(len(toks) - 1, -1, -1):
        t, a, e = toks[k]
        if not re.fullmatch(r"[\d,]+|[\d.]+%?", t) or not re.search(r"\d", t):
            break
        col = next((c for edge, c in EDGES.items() if abs(edge - e) <= 2), None)
        if col is None or col in vals:
            return line
        vals[col] = t
        first = a
    if not vals or set(vals) == {"p"}:
        return line
    if any(c != "p" and re.search(r"[.%]", v) for c, v in vals.items()):
        return line
    if "p" in vals and not vals["p"].endswith("%"):
        vals["p"] += "%"
    ints = {c: int(v.replace(",", "")) for c, v in vals.items() if c != "p"}
    have = [c for c in "aed" if c in ints]
    if "t" not in ints and len(have) == 3:
        ints["t"] = sum(ints[c] for c in "aed")
    elif "t" in ints and len(have) == 2:
        miss = next(c for c in "aed" if c not in ints)
        ints[miss] = ints["t"] - sum(ints[c] for c in have)
        if ints[miss] < 0:
            return line
    elif len(ints) != 4:
        return line
    out = line[:first].rstrip()
    for edge, c in EDGES.items():
        v = vals["p"] if c == "p" and "p" in vals else (f"{ints[c]:,}" if c in ints else "")
        if not v:
            continue
        out += " " * max(2, edge - len(out) - len(v)) + v
    return out


def trim_ocr_page(text):
    """Cut OCR lines just right of the table's last column (the rightmost end of
    a 'Day' / 'Election' header word): stamps, initials and dates written in the
    margin otherwise become extra values."""
    # glued header words: 'AbsenteeEarly Voting', 'TOTALAbsentee'
    text = re.sub(r"(?<=[a-zL])(?=(?:Early|Election|Voting|Absentee|Mail|Provisional)\b)", " ", text)
    right = 0
    for ln in text.splitlines():
        for m in re.finditer(r"\b(Day|Election|TOTAL|Voting|Early|VOTE\s*%)", ln):
            if re.search(r"\b(TOTAL|Absentee|Early|Voting)\b", ln) or \
                    re.fullmatch(r"\s*(?:(?:Election|Day|Early|Voting|Absentee|Mail|Provisional)\s*)+", ln):
                right = max(right, m.end())
    lines = text.splitlines()
    margin = 12
    tot_ends = [m.end() for ln in lines for m in re.finditer(r"\bTOTAL\b", ln)]
    if tot_ends:  # how far values sit right of their header on this page
        te = max(set(tot_ends), key=tot_ends.count)
        offs = [m.end() - te for ln in lines for m in re.finditer(r"\d[\d,]*", ln)
                if te - 8 <= m.start() and m.end() <= te + 20]
        if len(offs) >= 5:
            offs.sort()
            margin = max(12, offs[int(len(offs) * 0.9)] + 5)
    if right:
        lines = [ln[:right + margin].rstrip() for ln in lines]
    lines = [re.sub(r"Write\s*[-:;.\u00b7]?\s*[lI1|i]{0,2}n\s*[:;]\s*", "Write-In: ", ln) for ln in lines]
    lines = [re.sub(r"Write\s*[-:;.\u00b7]\s*[lI1|]n\b", "Write-In", ln) for ln in lines]
    return "\n".join(fix_ocr_digits(ln) for ln in lines if not ocr_junk(ln))


WORD_RE = re.compile(r"[A-Za-z][A-Za-z.,'\"()\-:&#/]{1,19}")


def ocr_junk(ln):
    """Margin marks, stamps and handwriting read by OCR: a line of only 1-2
    character tokens ('1 1 w v'), or one with no number and no plausible word
    ('www..', 'AYAYAYMYAYAY2YYCY ..M')."""
    toks = ln.split()
    if not toks:
        return False
    if re.match(r"(?i)^\s*(pct|prec|precinct|box|ward)\.?\s*#?\s*\w+", ln):
        return False  # precinct label ('PCT1')
    if all(len(t) <= 2 for t in toks):
        return True
    if any(re.fullmatch(r"\d[\d,]*%?", t) for t in toks) or DATE_RE.search(ln):
        return False
    return not any(re.search(r"[aeiouyAEIOUY]", run) for t in toks
                   for run in re.findall(r"[A-Za-z]{3,15}", t) if len(run) == len(re.sub(r"[^A-Za-z]", "", run)))


def fix_ocr_digits(ln):
    """In a row of numbers, isolated 'D'/'O'/'o'/'Q' tokens are OCR'd zeros and
    'l'/'I'/'|' are ones (only right of the label area)."""
    toks = list(re.finditer(r"\S+", ln))
    if sum(bool(re.fullmatch(r"[-_.,'`\u00b7:;]*[\d,]+%?[._,'`]*|\d[\d.,]*%", t.group(0))) for t in toks) < 1:
        return ln
    out = ln
    for t in reversed(toks):
        if t.start() < 40:
            continue
        g = re.fullmatch(r"(\d+)[.,]?(\d{1,3}\.\d{2}%)", t.group(0))
        if g and re.fullmatch(r"(?:\d|[1-9]\d|100)\.\d{2}%", t.group(0)):
            continue  # already a percentage
        if g:  # TOTAL glued to VOTE %: '663100.00%' -> '663 100.00%'
            tok = t.group(0)
            dot = re.fullmatch(r"(\d+)[.,]((?:\d|[1-9]\d|100)\.\d{2}%)", tok)
            if dot and int(dot.group(1)) > 0 and float(dot.group(2)[:-1]) > 0:
                tok = dot.group(1) + dot.group(2)
                out = out[:t.start()] + tok + " " + out[t.end():]
                splits = [len(dot.group(1))]
            else:
                splits = [i for i in range(1, len(tok)) if re.fullmatch(r"\d+", tok[:i])
                          and re.fullmatch(r"(?:\d|[1-9]\d|100)\.\d{2}%", tok[i:])
                          and float(tok[i:-1]) <= 100
                          and (float(tok[i:-1]) == 0) == (int(tok[:i]) == 0)]
            edge = sorted(LEARNED["total"])[len(LEARNED["total"]) // 2] if len(LEARNED.get("total", [])) >= 5 else None
            pick = [i for i in splits if edge is not None and abs(t.start() + i - edge) <= 1]
            if len(splits) == 1 or len(pick) == 1:
                i = splits[0] if len(splits) == 1 else pick[0]
                end = t.start() + len(tok)
                out = out[:t.start()] + tok[:i] + " " + tok[i:] + (out[end + 1:] if out[end:end + 1] == " " else out[end:])
            continue
            out = out[:t.start()] + " " * len(t.group(0)) + out[t.end():]
            continue
        pm = re.fullmatch(r"[-_.,'`\u00b7:;]*(\d[\d,]*?),?[._'`\u00b7:;]*", t.group(0))
        if pm and pm.group(0) == pm.group(1):
            pm = None
        if pm:  # '.286' -> '286'
            out = out[:t.start()] + pm.group(1).rjust(len(t.group(0))) + out[t.end():]
            continue
        rep = {"D": "0", "O": "0", "o": "0", "Q": "0", "l": "1", "I": "1", "|": "1", "T": "1"}.get(t.group(0))
        if rep:
            out = out[:t.start()] + rep.rjust(len(t.group(0))) + out[t.end():]
    return out


def confuse_fix(rec):
    """The one single-digit OCR confusion that makes total = sum of methods."""
    sols = []
    for f, v in rec.items():
        v = str(v)
        for i, ch in enumerate(v):
            for a in CONFUSE.get(ch, ""):
                nv = int(v[:i] + a + v[i + 1:])
                r2 = dict(rec, **{f: nv})
                if r2["total"] == sum(x for k, x in r2.items() if k != "total"):
                    sols.append(r2)
    if not sols:  # one digit dropped from a value ('77' read as '7')
        for f, v in rec.items():
            others = sum(x for k, x in rec.items() if k not in ("total", f))
            want = others if f == "total" else rec["total"] - others
            w, v = str(want), str(v)
            if want >= 0 and len(w) == len(v) + 1 and any(w[:i] + w[i + 1:] == v for i in range(len(w))):
                sols.append(dict(rec, **{f: want}))
    if len(sols) > 1:
        AMBIG.append(sols)
    return sols[0] if len(sols) == 1 else None


AMBIG = []  # confuse_fix's ambiguous candidates, for the race-total check


def pages(pdf):
    global OCR_MODE
    LEARNED.clear()
    if pdf.endswith(".txt"):  # OCR output (ocr_2026.py --formfeed): pages split by \f
        OCR_MODE = True
        with open(pdf) as fh:
            return [trim_ocr_page(pg) for pg in fh.read().split("\f")]
    if os.environ.get("REBUILD_CHARS"):
        return rebuilt_pages(pdf)
    out = subprocess.run(["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True, check=True)
    return out.stdout.split("\f")


def parse(pdfs, county):
    rows, anomalies = [], []
    seen_stats = set()
    good, repaired, cols = None, None, []
    tvc = {}
    wi_detail = {}  # OCR: write-in breakdown sums per race (checks the Write-ins row)
    last_precinct = None
    race_start, pending_rows, pending_summary = 0, [], []
    cts = {}
    race_done = False
    for pdf in pdfs:
        for page in pages(pdf):
            lines = page.splitlines()
            nb = [i for i, l in enumerate(lines) if l.strip()]
            if not nb:
                continue
            dates = [i for i in nb[:6] if DATE_RE.search(lines[i])]
            di = (dates[-1] if OCR_MODE else dates[0]) if dates else None
            if di is None and OCR_MODE and last_precinct is not None and \
                    re.match(r"(?i)^(election\s+)?(pct|precinct|prec)\.?\s*\w+$", lines[nb[0]].strip()):
                di = nb[0] - 1  # header lost: the page starts at its precinct label
                anomalies.append(("ocr page without header parsed", lines[nb[0]].strip()[:60]))
            if di is None:
                anomalies.append(("no date line", lines[nb[0]][:80]))
                continue
            after = [i for i in nb if i > di]
            if OCR_MODE:  # report subtitle between the date and the precinct label
                after = [i for i in after if not re.fullmatch(r"(?i)precinct\s+results|totals", lines[i].strip())] \
                    if after and re.fullmatch(r"(?i)precinct\s+results|totals", lines[after[0]].strip()) else after
            if not after:
                continue
            first = lines[after[0]].strip()
            if OCR_MODE and (first.upper().startswith("STATISTICS") or
                             (len(after) > 1 and VOTE_FOR_RE.match(lines[after[1]].strip()))):
                # no precinct header: a precinct's continuation page, or a county summary
                if last_precinct is None:
                    anomalies.append(("county summary page skipped", first[:60]))
                    continue
                precinct = last_precinct
                after = [after[0] - 1] + after  # parse the page from its first line
            else:
                label0 = first.lstrip(" .,:;'\"`-\uff1a|") if OCR_MODE else first
                precinct = precinct_name(re.sub(r"\s{2,}.*$", "", label0))
            last_precinct = precinct
            buf, header, office, fields = [], [], None, None
            last = None  # last candidate row dict (for wrapped names)
            skip_wrap = False
            in_stats, pending = False, None

            def stat(label, vals):
                low = re.sub(r"\s*-\s*", " - ", label.lower())
                if low.startswith(("registered voters", "voter registration")):
                    if ("reg", precinct) in seen_stats:
                        return
                    seen_stats.add(("reg", precinct))
                    rows.append(dict(precinct=precinct, office="Registered Voters", district="",
                                     party="", candidate="", votes=vals[0]))
                elif low.startswith("ballots cast - total") or low == "ballots cast":
                    if precinct in seen_stats:
                        return
                    seen_stats.add(precinct)
                    flds = fields or methods_from_header(header) or ["total"]
                    rec = dict(zip(flds, vals)) if len(flds) == len(vals) else {"total": vals[0]}
                    total = rec.pop("total", vals[0])
                    rows.append(dict(precinct=precinct, office="Ballots Cast", district="",
                                     party="", candidate="", votes=total, **rec))

            for i in after[1:]:
                s = WATERMARK_RE.sub(lambda mm: " " * len(mm.group(0)), lines[i]).rstrip()
                if not s.strip():
                    continue
                st = s.strip()
                if FOOTER_RE.search(st):
                    continue
                if st.upper().startswith("STATISTICS"):
                    in_stats = True
                    rest = s.lstrip()[len("Statistics"):]
                    if rest.strip():
                        header.append(" " * (len(s) - len(s.lstrip()) + len("Statistics")) + rest)
                    buf = []
                    continue
                if is_header_line(st):
                    header.append(s)
                    continue
                if VOTE_FOR_RE.match(st):
                    in_stats = False
                    title = " ".join(b.strip() for b in buf)
                    buf = []
                    if not title:
                        anomalies.append(("vote for without title", precinct))
                        title = "UNKNOWN"
                    office = (title, *normalize_office(title))
                    fields = None
                    header = []
                    last = None
                    race_start, pending_rows, pending_summary = len(rows), [], []
                    race_done = False
                    continue
                if OCR_MODE:
                    nxt = next((lines[j] for j in after if j > i and lines[j].strip()), "")
                    if VOTE_FOR_RE.match(nxt.strip()) and re.search(r"[A-Za-z]{3}", st):
                        buf.append(re.sub(r"(\s{3,}\d+)+\s*$", "", s))  # title with a stray mark
                        continue
                m = DATA_RE.match(s)
                if m and m.group(1) and not re.search(r"[A-Za-z]", m.group(1)):
                    m = None
                if in_stats:
                    if m and m.group(1):
                        vals = [to_int(t) for t in m.group(2).split() if not t.endswith("%")]
                        if vals:
                            stat(m.group(1).strip(), vals)
                        pending = None
                    elif m or re.fullmatch(r"\s*" + NUM + r"(?:\s+" + NUM + r")*\s*", s):
                        toks = s.split() if not m else m.group(2).split()
                        pending = [to_int(t) for t in toks if not t.endswith("%")] or None
                    elif pending and re.match(r"^(Registered Voters|Ballots Cast|Voter Turnout)", st, re.I):
                        stat(st, pending)
                        pending = None
                    else:
                        buf.append(s)
                    continue
                if not m and OCR_MODE and (good or header):
                    if header:
                        hf, hc = methods_from_header(header), header_cols(header)
                        if "total" in hf:
                            good = (hf, hc)
                    rep = ocr_repair(s, good[1], good[0]) if good else None
                    if rep and rep[0] and re.search(r"[A-Za-z]", rep[0]):
                        m = re.match(r"(.*)", "")  # handled below as a data row
                        repaired = rep
                if not m and OCR_MODE and office is not None and not re.search(r"\d", st) \
                        and ocr_label(re.sub(r"[^\w\s-]", "", st).strip()) in ("Overvotes", "Undervotes"):
                    which = ocr_label(re.sub(r"[^\w\s-]", "", st).strip())
                    buf = []  # junk above a summary label is not a wrapped name
                    r = dict(precinct=precinct, office=office[1], district=office[2], party="",
                             candidate="Over Votes" if which == "Overvotes" else "Under Votes", votes=None)
                    rows.append(r)
                    pending_summary.append(r)
                    last = None
                    continue
                glyph = re.match(r"^\s*([A-Za-z][^\d]*?[a-z.])\s{3,}[^\x00-\x7f][^\w\s]?\s*$", st) \
                    if OCR_MODE else None  # value OCR'd as a non-Latin glyph
                if not m and OCR_MODE and office is not None and not buf and (
                        glyph or PARTY_RE.match(re.sub(r"^[^\w\"(]+", "", st))):
                    lab = glyph.group(1).strip() if glyph else re.sub(r"^[^\w\"(]+", "", st)
                    pm = PARTY_RE.match(lab)
                    r = dict(precinct=precinct, office=office[1], district=office[2],
                             party=party_code(pm.group(1)) if pm else "",
                             candidate=(pm.group(2) if pm else lab).strip(), votes=None)
                    rows.append(r)
                    pending_rows.append(r)
                    last = None
                    continue
                if not m:
                    if re.fullmatch(r"\s*" + NUM + r"(?:\s+" + NUM + r")*\s*", s):
                        nums = [int(x.replace(",", "")) for x in re.findall(r"(?<![\d.])\d[\d,]*(?![\d.%])", s)]
                        flds_ = fields or next((c for c in (methods_from_header(header), ["total"])
                                                if len(c) == len(nums)), None)
                        if OCR_MODE and office is not None and nums and flds_ and len(nums) == len(flds_):
                            rec_ = dict(zip(flds_, nums))
                            tot_ = rec_.pop("total")
                            target = pending_rows[-1] if pending_rows and pending_rows[-1]["votes"] is None else None
                            if target is not None:  # values of the label line just above
                                target.update(votes=tot_, **rec_)
                                pending_rows.remove(target)
                            else:  # label lost: resolved later (FOR/AGAINST)
                                rows.append(dict(precinct=precinct, office=office[1], district=office[2],
                                                 party="", candidate="?", votes=tot_, **rec_))
                            anomalies.append(("ocr bare numbers used", f"{precinct} | {st[:100]}"))
                            continue
                        anomalies.append(("bare numbers", f"{precinct} | {st[:100]}"))
                        continue
                    buf.append(s)
                    continue
                if repaired:
                    label, vals = repaired
                    repaired = None
                else:
                    label = (m.group(1) or "").strip()
                    nums = [t for t in m.group(2).split() if not t.endswith("%")]
                    vals = [to_int(t) for t in nums]
                if header:
                    fields = methods_from_header(header)
                    cols = header_cols(header)
                    header = []
                    if "total" in fields and not (OCR_MODE and good and len(fields) < len(good[0])):
                        good = (fields, cols)
                    elif OCR_MODE and good:
                        fields, cols = good  # header misread by OCR: reuse the last good one
                if buf:
                    # continuation of the previous row's wrapped name
                    if last is not None and not skip_wrap:
                        last["candidate"] += " " + " ".join(b.strip() for b in buf)
                    buf = []
                skip_wrap = False
                if fields is None:
                    fields = ["total"]
                if OCR_MODE:
                    label = ocr_label(re.sub(r"^[^\w\"(]+", "", label))
                low = label.lower()
                if low.startswith(("registered voters", "ballots cast", "voter turnout", "voter registration")):
                    if vals:
                        stat(label, vals)
                    continue
                if len(vals) != len(fields) and OCR_MODE:
                    rep = ocr_repair(s, cols, fields)
                    if rep and re.search(r"[A-Za-z]{2}", rep[0]):
                        label, vals = ocr_label(rep[0]), rep[1]
                        low = label.lower()
                gl = re.search(r"(?<!\S)(\d+)[.,]?((?:\d|[1-9]\d|100)\.\d{2})%", s) if OCR_MODE else None
                if len(vals) != len(fields) and gl and fields == ["total"] and office is not None and \
                        not low.startswith(("total votes cast", "contest totals")):
                    tok = gl.group(1) + gl.group(2)
                    splits = [(int(tok[:i]), float(tok[i:])) for i in range(1, len(tok))
                              if re.fullmatch(r"(?:\d|[1-9]\d|100)\.\d{2}", tok[i:]) and float(tok[i:]) <= 100]
                    pm = PARTY_RE.match(label)
                    r = dict(precinct=precinct, office=office[1], district=office[2],
                             party=party_code(pm.group(1)) if pm else "",
                             candidate=re.sub(r"\s+", " ", pm.group(2) if pm else label).strip(),
                             votes=None, _glued=splits)
                    rows.append(r)
                    last = r
                    continue
                if len(vals) != len(fields) and OCR_MODE and office is not None and \
                        low.startswith(("overvotes", "undervotes")):
                    r = dict(precinct=precinct, office=office[1], district=office[2], party="",
                             candidate="Over Votes" if low.startswith("over") else "Under Votes", votes=None,
                             _partial=vals)
                    rows.append(r)
                    pending_summary.append(r)
                    continue
                if len(vals) != len(fields) and OCR_MODE and office is not None and \
                        (re.match(r"(?:(?:REP|DEM|LIB|GRN|IND)\s+)?[A-Z][a-z]+[ .][A-Z]", label)
                         or low.startswith("write-in totals")) and \
                        not low.startswith(("total votes", "contest totals", "write-in:", "not assigned")):
                    pm = PARTY_RE.match(label)
                    r = dict(precinct=precinct, office=office[1], district=office[2],
                             party=party_code(pm.group(1)) if pm else "",
                             candidate="Write-ins" if low.startswith("write-in totals")
                             else re.sub(r"\s+", " ", pm.group(2) if pm else label).strip(), votes=None)
                    rows.append(r)
                    last = r if r["candidate"] != "Write-ins" else None
                    anomalies.append(("ocr unreadable values, pending", f"{precinct} | {s.strip()[:120]}"))
                    continue
                if len(vals) != len(fields):
                    anomalies.append(("count mismatch", f"{precinct} | {s.strip()[:120]} | {fields}"))
                    continue
                rec = dict(zip(fields, vals))
                if OCR_MODE and "total" in rec and len(rec) > 1:
                    if rec["total"] == sum(v for k, v in rec.items() if k != "total"):
                        learn_edges(s, fields)
                    else:
                        rep = ocr_repair(s, cols, fields)
                        cf = confuse_fix(rec)
                        if rep:
                            rec = dict(zip(fields, rep[1]))
                        elif cf:
                            anomalies.append(("ocr digit repaired (row identity)", f"{precinct} | {label} {rec} -> {cf}"))
                            rec = cf
                        elif AMBIG:
                            rec = dict(rec, _alts=AMBIG.pop())
                            AMBIG.clear()
                        else:
                            anomalies.append(("sum mismatch", f"{precinct} | {s.strip()[:120]}"))
                total = rec.pop("total")
                alts = rec.pop("_alts", None)
                if OCR_MODE and low.startswith("total votes cast") and office is not None:
                    tvc[(precinct, office[1], office[2])] = dict(rec, total=total)
                    if len(pending_rows) == 1:
                        pr = pending_rows[0]
                        others = [x for x in rows[race_start:] if x is not pr and
                                  x["candidate"] not in ("Over Votes", "Under Votes")]
                        fill = {"votes": total - sum(int(x["votes"]) for x in others)}
                        for f in rec:
                            fill[f] = rec[f] - sum(int(x.get(f) or 0) for x in others)
                        if all(v >= 0 for v in fill.values()):
                            pr.update(fill)
                            anomalies.append(("ocr value filled from race total",
                                              f"{precinct} {office[1]} {pr['candidate']}: {fill}"))
                    pending_rows = []
                if OCR_MODE and office is not None and (low.startswith("write-in:") or low.startswith("not assigned")):
                    k = (precinct, office[1], office[2])
                    wi_detail[k] = wi_detail.get(k, 0) + total
                if OCR_MODE and low.startswith("contest totals") and office is not None:
                    k = (precinct, office[1], office[2])
                    cts[k] = dict(rec, total=total)
                    if len(pending_summary) == 1 and k in tvc:
                        pr = pending_summary[0]
                        other = [x for x in rows[race_start:] if x is not pr and
                                 x["candidate"] in ("Over Votes", "Under Votes")]
                        if len(other) == 1:
                            fill = {"votes": total - tvc[k]["total"] - int(other[0]["votes"])}
                            for f in rec:
                                if f in tvc[k]:
                                    fill[f] = rec[f] - tvc[k][f] - int(other[0].get(f) or 0)
                            if all(v >= 0 for v in fill.values()):
                                pr.update(fill)
                                anomalies.append(("ocr value filled from contest total",
                                                  f"{precinct} {office[1]} {pr['candidate']}: {fill}"))
                    pending_summary = []
                    # Under Votes = Contest Totals - Total Votes Cast - Over Votes, per column
                    if k in tvc:
                        ou = {x["candidate"]: x for x in rows[race_start:]
                              if x["candidate"] in ("Over Votes", "Under Votes") and x["votes"] is not None}
                        if len(ou) == 2:
                            uv, ov = ou["Under Votes"], ou["Over Votes"]
                            want = {"votes": total - tvc[k]["total"] - int(ov["votes"])}
                            for f in rec:
                                if f in tvc[k]:
                                    want[f] = rec[f] - tvc[k][f] - int(ov.get(f) or 0)
                            have = {f: int(uv.get(f) or 0) for f in want}
                            if want != have and min(want.values()) >= 0 and \
                                    want["votes"] == sum(v for f, v in want.items() if f != "votes"):
                                anomalies.append(("ocr under votes corrected from contest total",
                                                  f"{k} {have} -> {want}"))
                                uv.update(want)
                if OCR_MODE and low.startswith("contest totals") and office is not None:
                    # the race is over: rows before the next title belong to a race
                    # whose title OCR lost (cleanup reassigns it by its candidates)
                    office = (office[0], "Unknown Race", "")
                    race_start, pending_rows, pending_summary = len(rows), [], []
                if low.startswith(("total votes cast", "contest totals", "not assigned", "rejected write-in",
                                   "unresolved write-in")) or low.startswith("write-in:"):
                    skip_wrap = True
                    last = None
                    continue
                if office is None:
                    anomalies.append(("row without office", f"{precinct} | {st[:100]}"))
                    continue
                party = ""
                if low.startswith("overvotes"):
                    cand = "Over Votes"
                elif low.startswith("undervotes"):
                    cand = "Under Votes"
                elif low.startswith("write-in totals"):
                    cand = "Write-ins"
                else:
                    pm = PARTY_RE.match(label)
                    if pm:
                        party, cand = party_code(pm.group(1)), pm.group(2).strip()
                    else:
                        cand = label
                cand = re.sub(r"\s+", " ", cand)
                if OCR_MODE and race_done and cand not in ("Over Votes", "Under Votes", "Write-ins"):
                    # a candidate after the race's Under Votes with no new title: OCR lost the title
                    office = (office[0], "Unknown Race", "")
                    race_start, pending_rows, pending_summary = len(rows), [], []
                race_done = OCR_MODE and cand == "Under Votes"
                r = dict(precinct=precinct, office=office[1], district=office[2], party=party,
                         candidate=cand, votes=total, **rec)
                if alts:
                    r["_alts"] = alts
                rows.append(r)
                last = r if cand not in ("Over Votes", "Under Votes", "Write-ins") else None
    # Over/Under rows OCR read only partly, in layouts without Contest Totals:
    # per column, Over + Under = Ballots Cast - Total Votes Cast. Fill only when
    # the result agrees with the values OCR did read (total first, rest in order).
    bc = {r["precinct"]: dict(r) for r in rows if r["office"] == "Ballots Cast"}
    # ballots per column for a precinct whose Ballots Cast row lost its method
    # values: the most common Total Votes Cast + Over + Under among its races
    from collections import Counter as _C
    vecs = {}
    for k, t in tvc.items():
        ou = [r for r in rows if (r["precinct"], r["office"], r["district"]) == k
              and r["candidate"] in ("Over Votes", "Under Votes") and r["votes"] is not None and "_partial" not in r]
        if len(ou) == 2:
            v = tuple(sorted((f, t[f] + sum(int(r.get("votes" if f == "total" else f) or 0) for r in ou)) for f in t))
            vecs.setdefault(k[0], _C())[v] += 1
    for p_, c_ in vecs.items():
        v, n = c_.most_common(1)[0]
        v = dict(v)
        b = bc.get(p_)
        if b and n >= 3 and v["total"] == int(b["votes"]) and any(b.get(f) in (None, "") for f in v if f != "total"):
            for f in v:
                if f != "total":
                    b[f] = v[f]
            anomalies.append(("ocr ballots by column from races", f"{p_} {v}"))
    def subseq(a, b):
        it = iter(b)
        return all(x in it for x in a)
    race_rows = {}
    for r in rows:
        if r["candidate"] in ("Over Votes", "Under Votes"):
            race_rows.setdefault((r["precinct"], r["office"], r["district"]), []).append(r)
    for k, pair in race_rows.items():
        pend = [r for r in pair if r["votes"] is None or "_partial" in r]
        t, b = tvc.get(k), bc.get(k[0])
        if not pend or not t or not b or len(pair) != 2:
            continue
        flds = ["votes"] + [f for f in t if f != "total"]
        if any(f != "votes" and f not in b for f in flds):
            continue
        room = {f: int(b[f]) - t["total" if f == "votes" else f] for f in flds}
        other = [r for r in pair if r not in pend]
        if other:
            fill = {f: room[f] - int(other[0].get(f) or 0) for f in flds}
            targets = [(pend[0], fill)]
        else:  # both partial: Over Votes read as all zero
            ov, uv = sorted(pair, key=lambda r: r["candidate"] != "Over Votes")
            if not ov.get("_partial") or any(ov["_partial"]):
                continue
            targets = [(ov, {f: 0 for f in flds}), (uv, room)]
        ok = all(min(fill.values()) >= 0 and fill["votes"] == sum(v for f, v in fill.items() if f != "votes")
                 and (not r.get("_partial") or subseq(r["_partial"], [fill[f] for f in flds]))
                 for r, fill in targets)
        if ok:
            for r, fill in targets:
                r.update(fill)
                anomalies.append(("ocr over/under from ballots cast", f"{k} {r['candidate']}: {fill}"))
    for k, pair in race_rows.items():  # ambiguous Over/Under: the alternative that fits ballots cast
        t, b = tvc.get(k), bc.get(k[0])
        for r in pair:
            if not r.get("_alts") or not t or not b or len(pair) != 2:
                continue
            o = [x for x in pair if x is not r][0]
            if o["votes"] is None:
                continue
            flds = ["votes"] + [f for f in t if f != "total"]
            if any(f != "votes" and f not in b for f in flds):
                continue
            want = {f: int(b[f]) - t["total" if f == "votes" else f] - int(o.get(f) or 0) for f in flds}
            fits = [a for a in r["_alts"] if {("votes" if f == "total" else f): v for f, v in a.items()} == want]
            if len(fits) == 1:
                r.update(want)
                r.pop("_alts")
                anomalies.append(("ocr digit repaired (ballots cast chose)", f"{k} {r['candidate']}: {want}"))
    for r in rows:  # TOTAL glued to VOTE %: the split whose share of the race matches
        g = r.pop("_glued", None)
        t = tvc.get((r["precinct"], r["office"], r["district"]))
        if g and t and t["total"]:
            fit = [v for v, pct in g if abs(100 * v / t["total"] - pct) < 0.006]
            if len(fit) == 1:
                r["votes"] = fit[0]
                anomalies.append(("ocr glued total split by vote share", f"{r['precinct']} {r['office']} {r['candidate']}: {fit[0]}"))
    by_race = {}
    for r in rows:
        if r["candidate"] not in ("Over Votes", "Under Votes") and r["office"] not in ("Registered Voters", "Ballots Cast"):
            by_race.setdefault((r["precinct"], r["office"], r["district"]), []).append(r)
    for k, rr in by_race.items():  # one valueless candidate row: the race total's remainder
        none = [r for r in rr if r["votes"] is None]
        t = tvc.get(k)
        if len(none) == 1 and t:
            others = [r for r in rr if r["votes"] is not None]
            fill = {"votes": t["total"] - sum(int(r["votes"]) for r in others)}
            for f in t:
                if f != "total":
                    fill[f] = t[f] - sum(int(r.get(f) or 0) for r in others)
            if min(fill.values()) >= 0:
                none[0].update(fill)
                anomalies.append(("ocr value filled from race total", f"{k} {none[0]['candidate']}: {fill}"))
    for k, rr in by_race.items():  # one row lacking one method value: the race total's remainder
        t = tvc.get(k)
        if not t or any(r["votes"] is None for r in rr):
            continue
        for f in [f for f in t if f != "total"]:
            lack = [r for r in rr if r.get(f) in (None, "")]
            if len(lack) == 1:
                v = t[f] - sum(int(r.get(f) or 0) for r in rr if r is not lack[0])
                other = sum(int(lack[0].get(m) or 0) for m in t if m not in ("total", f))
                if v >= 0 and int(lack[0]["votes"]) == v + other:
                    lack[0][f] = v
                    anomalies.append(("ocr method value filled from race total", f"{k} {lack[0]['candidate']}: {f}={v}"))
    for k, rr in by_race.items():  # a value line whose label was lost: the missing FOR/AGAINST
        q = [r for r in rr if r["candidate"] == "?"]
        names = {r["candidate"].upper() for r in rr}
        if len(q) == 1 and names & {"FOR", "AGAINST"} and len({"FOR", "AGAINST"} - names) == 1:
            q[0]["candidate"] = ({"FOR", "AGAINST"} - names).pop()
            anomalies.append(("ocr lost label resolved", f"{k} {q[0]['candidate']}"))
    for r in rows:
        if r["candidate"] == "?":  # ocr_cleanup names it from the race's other precincts
            anomalies.append(("ocr row without label kept as '?'", f"{r['precinct']} {r['office']} {r['votes']}"))
    for r in rows:
        r.pop("_partial", None)
    for r in [r for r in rows if r["votes"] is None]:
        anomalies.append(("ocr row without value dropped", f"{r['precinct']} {r['office']} {r['candidate']}"))
    rows = [r for r in rows if r["votes"] is not None]
    def junk_label(c):
        if c in ("Write-ins", "Over Votes", "Under Votes") or c.upper() in ("FOR", "AGAINST", "YES", "NO"):
            return False
        mixed = re.search(r"[A-Z][a-z]{2,}", c)
        return not mixed or not re.search(r"[A-Za-z]{3,}", c)
    if tvc:  # OCR: each race's candidate sums must equal its Total Votes Cast row
        races = {}
        for r in rows:
            if r["candidate"] in ("Over Votes", "Under Votes") or r["office"] in ("Registered Voters", "Ballots Cast"):
                continue
            races.setdefault((r["precinct"], r["office"], r["district"]), []).append(r)
        for k, t in tvc.items():
            rr = races.get(k, [])
            methods = [f for f in t if f != "total"]
            for r in rr:
                alts = r.pop("_alts", None)
                if not alts:
                    continue
                okalts = []
                for a in alts:
                    a = {("votes" if f == "total" else f): v for f, v in a.items()}
                    trial = [dict(x, **a) if x is r else x for x in rr]
                    if all(sum(int(x.get(f) or 0) for x in trial) == t[("total" if f == "votes" else f)]
                           for f in a):
                        okalts.append(a)
                if len(okalts) == 1:
                    anomalies.append(("ocr digit repaired (race total chose)", f"{k} {r['candidate']}: {okalts[0]}"))
                    r.update(okalts[0])
                else:
                    anomalies.append(("sum mismatch (ambiguous)", f"{k} {r['candidate']}"))
            d = t["total"] - sum(int(r["votes"]) for r in rr)
            junk = [r for r in rr if junk_label(r["candidate"])]
            if junk and d == -sum(int(r["votes"]) for r in junk):
                for r in junk:
                    anomalies.append(("ocr junk row dropped", f"{k} {r['candidate']!r} {r['votes']}"))
                drop = {id(r) for r in junk}
                rows[:] = [r for r in rows if id(r) not in drop]
                rr = races[k] = [r for r in rr if id(r) not in drop]
                d = 0
            if d and not methods:
                # one OCR digit confusion in one candidate's value explains the gap
                fixes = []
                for r in rr:
                    if r["candidate"] == "Write-ins" and wi_detail.get(k) == int(r["votes"]):
                        continue  # confirmed by its own breakdown
                    v = str(r["votes"])
                    for pos, ch in enumerate(v):
                        for alt in CONFUSE.get(ch, ""):
                            nv = int(v[:pos] + alt + v[pos + 1:])
                            if nv - int(v) == d:
                                fixes.append((r, nv))
                if len(fixes) == 1:
                    r, nv = fixes[0]
                    anomalies.append(("ocr digit repaired", f"{k} {r['candidate']}: {r['votes']} -> {nv}"))
                    r["votes"] = nv
                    d = 0
            if methods:
                # one row whose digit confusions (one per mismatched column) fix
                # every mismatched column and keep its own total = sum of methods
                cols_ = ["votes"] + methods
                tkey = {"votes": "total"}
                diff = {c: t[tkey.get(c, c)] - sum(int(r.get(c) or 0) for r in rr) for c in cols_}
                bad_c = [c for c in cols_ if diff[c]]
                if bad_c and len(bad_c) <= 3:
                    sols = []
                    for r in rr:
                        if r["candidate"] == "Write-ins" and wi_detail.get(k) == int(r["votes"]):
                            continue
                        opts = []
                        for c in bad_c:
                            v = str(r.get(c) or 0)
                            o = [int(v[:i] + a + v[i + 1:]) for i, ch in enumerate(v)
                                 for a in CONFUSE.get(ch, "") if int(v[:i] + a + v[i + 1:]) - int(v) == diff[c]]
                            opts.append(o)
                        if all(len(o) == 1 for o in opts):
                            new = {c: o[0] for c, o in zip(bad_c, opts)}
                            vals_ = {c: new.get(c, int(r.get(c) or 0)) for c in cols_}
                            if vals_["votes"] == sum(vals_[m] for m in methods):
                                sols.append((r, new))
                    if len(sols) == 1:
                        r, new = sols[0]
                        anomalies.append(("ocr digit repaired", f"{k} {r['candidate']}: "
                                          + ", ".join(f"{c} {r[c]}->{v}" for c, v in new.items())))
                        for c, v in new.items():
                            r[c] = v
            got = {"total": sum(int(r["votes"]) for r in rr)}
            for f in methods:
                got[f] = sum(int(r[f]) for r in rr if r.get(f) not in (None, ""))
            bad = {f: (got.get(f), v) for f, v in t.items() if got.get(f) != v}
            if bad and k in cts:
                # candidates + Over + Under = Contest Totals: the TVC row is the misread one
                ou = [r for r in rows if (r["precinct"], r["office"], r["district"]) == k
                      and r["candidate"] in ("Over Votes", "Under Votes") and r["votes"] is not None]
                if len(ou) == 2 and all(
                        got[f] + sum(int(r.get("votes" if f == "total" else f) or 0) for r in ou) == cts[k].get(f)
                        for f in got):
                    anomalies.append(("ocr tvc misread (contest totals verified)", f"{k} {bad}"))
                    bad = {}
                elif len(ou) == 2:
                    # TVC and Under Votes both misread: Under = CT - candidates - Over, anchored on
                    # the Under Votes total OCR read and checked by its own identity
                    ov = [r for r in ou if r["candidate"] == "Over Votes"][0]
                    uv = [r for r in ou if r["candidate"] == "Under Votes"][0]
                    want = {("votes" if f == "total" else f):
                            cts[k].get(f, 0) - got[f] - int(ov.get("votes" if f == "total" else f) or 0) for f in got}
                    if want["votes"] == int(uv["votes"]) and min(want.values()) >= 0 and \
                            want["votes"] == sum(v for f, v in want.items() if f != "votes"):
                        anomalies.append(("ocr tvc + under votes misread (contest totals verified)",
                                          f"{k} {bad}; under {dict((f, uv.get(f)) for f in want)} -> {want}"))
                        uv.update(want)
                        bad = {}
            if bad and methods:
                # the Total Votes Cast row itself misread: each bad value is one digit
                # confusion away from the candidate sum, and the corrected row adds up
                def near(a, b):
                    a, b = str(a), str(b)
                    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1 and \
                        all(x == y or y in CONFUSE.get(x, "") or x in CONFUSE.get(y, "") for x, y in zip(a, b))
                fixed = dict(t, **{f: got[f] for f in bad})
                if all(near(v, g) for f, (g, v) in bad.items()) and \
                        fixed["total"] == sum(fixed[m] for m in methods):
                    anomalies.append(("ocr tvc misread (candidates verified)", f"{k} {bad}"))
                    bad = {}
            if bad:
                anomalies.append(("race total mismatch", f"{k} {bad}"))
    for r in rows:
        if r.pop("_alts", None):
            anomalies.append(("sum mismatch (ambiguous)", f"{r['precinct']} {r['office']} {r['candidate']}"))
    return rows, anomalies


def merge_dups(rows):
    out, idx = [], {}
    for r in rows:
        k = (r["precinct"], r["office"], r["district"], r["party"], r["candidate"])
        if k in idx:
            t = idx[k]
            for f, v in r.items():
                if f not in ("precinct", "office", "district", "party", "candidate") and isinstance(v, int):
                    t[f] = t.get(f, 0) + v
        else:
            idx[k] = dict(r)
            out.append(idx[k])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--county", required=True)
    ap.add_argument("-o", "--out")
    ap.add_argument("--merge-dups", action="store_true",
                    help="sum rows repeated within a race (source lists a candidate twice)")
    ap.add_argument("pdfs", nargs="+")
    a = ap.parse_args()
    rows, anomalies = parse(a.pdfs, a.county)
    if a.merge_dups:
        rows = merge_dups(rows)
    for kind, s in (anomalies if os.environ.get("ALL_ANOMALIES") else anomalies[:20]):
        print(f"  ANOMALY {kind}: {s[:170]}")
    if len(anomalies) > 20:
        print(f"  ... {len(anomalies)} anomalies total")
    bad = check_rows(rows, a.county)
    path, n = write_rows(a.county, rows, a.out)
    print(f"{a.county}: {n} rows, {len(anomalies)} anomalies, {bad} sum mismatches -> {path}")


if __name__ == "__main__":
    main()
