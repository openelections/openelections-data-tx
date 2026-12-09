#!/usr/bin/env python3
"""Compact page transcription -> ocr_claude_2026.py JSON, with arithmetic checks.

Hand (in-session) transcription of one Hart results page: compact lines on stdin
are written as ocr_claude_2026.py JSON and checked (row identity, Cast Votes,
ballots per race) so a misread shows at once.

Usage: uv run python3 python-parsers/page_json_2026.py OUT.json < page.txt
  P <precinct> | <ballots> | <registered>     (use - for unreadable)
  COLS a | b | c | Total                       (optional; default Absentee/Early/Election Day/Total)
  R <title>                                    (R with empty title = continued race)
  C <name> | <party> | n n n n
  CV n n n n / UV n n n n / OV n n n n
  S <title> | <name> | <party> | n n n n | under n n n n   (one candidate, no overvotes)
"""
import json
import sys

DEF = ["Absentee Voting", "Early Voting", "Election Day Voting", "Total"]


def nums(s):
    return [None if x in ("-", "?") else int(x.replace(",", "")) for x in s.split()]


out = {"precinct": "", "ballots_cast": None, "registered_voters": None, "races": []}
cols = DEF
race = None
for ln in sys.stdin.read().splitlines():
    ln = ln.strip()
    if not ln:
        continue
    tag, _, rest = ln.partition(" ")
    if tag == "P":
        p = [x.strip() for x in rest.split("|")]
        out["precinct"] = p[0]
        if len(p) > 1 and p[1] not in ("-", ""):
            out["ballots_cast"] = int(p[1])
        if len(p) > 2 and p[2] not in ("-", ""):
            out["registered_voters"] = int(p[2])
    elif tag == "COLS":
        cols = [x.strip() for x in rest.split("|")]
    elif tag == "R":
        race = {"title": rest.strip(), "columns": cols, "candidates": [], "cast_votes": [], "undervotes": [], "overvotes": []}
        out["races"].append(race)
    elif tag == "C":
        name, party, v = [x.strip() for x in rest.split("|")]
        race["candidates"].append({"name": name, "party": party, "votes": nums(v)})
    elif tag == "S":  # one-candidate race, no overvotes: S title | name | party | votes | undervotes
        title, name, party, v, u = [x.strip() for x in rest.split("|")]
        v = nums(v)
        out["races"].append({"title": title, "columns": cols, "candidates": [{"name": name, "party": party, "votes": v}],
                             "cast_votes": v, "undervotes": nums(u), "overvotes": [0] * len(v)})
    elif tag in ("CV", "UV", "OV"):
        race[{"CV": "cast_votes", "UV": "undervotes", "OV": "overvotes"}[tag]] = nums(rest)
    else:
        raise SystemExit(f"bad line: {ln}")

ok = True
for r in out["races"]:
    n = len(r["columns"])
    rows = [(c["name"], c["votes"]) for c in r["candidates"]] + [(k, r[k]) for k in ("cast_votes", "undervotes", "overvotes")]
    for name, v in rows:
        if len(v) != n:
            print(f"  LEN {r['title']} {name} {v}"); ok = False
        elif None not in v and n > 1 and sum(v[:-1]) != v[-1]:
            print(f"  ROW {r['title']} {name} {v}"); ok = False
    cv = r["cast_votes"]
    if cv and all(None not in c["votes"] for c in r["candidates"]):
        s = [sum(c["votes"][i] for c in r["candidates"]) for i in range(n)]
        if s != cv:
            print(f"  CAST {r['title']} sum {s} vs {cv}"); ok = False
bal = {tuple(sum(x) for x in zip(r["cast_votes"], r["undervotes"], r["overvotes"]))
       for r in out["races"] if r["cast_votes"] and r["undervotes"] and r["overvotes"]
       and None not in r["cast_votes"] + r["undervotes"] + r["overvotes"]}
print(f"  {sys.argv[1].split('/')[-1]}: precinct {out['precinct']}, {len(out['races'])} races, ballots/race {sorted(b[-1] for b in bal)} band {out['ballots_cast']}"
      + ("" if ok else "  <-- CHECK"))
json.dump(out, open(sys.argv[1], "w"), indent=1)
