"""Johnson County, Nov. 3, 2026 general: Electionware custom table (PCT BY PCT).

The report is a scanned image with one table per race, so it was transcribed
from the page images into vision_txt/johnson_general_2026.txt. Each race lists
its columns (party or W for write-in, then U for undervotes); T is the printed
Totals row. Every precinct row must add up to that precinct's ballots cast (the
report shows no overvotes) and every column must add up to the printed total.

Usage: uv run python3 python-parsers/parse_2026_general_johnson.py
"""
import os

from general_2026 import normalize_office, write_rows

SRC = os.path.join(os.path.dirname(__file__), "vision_txt", "johnson_general_2026.txt")


def main():
    races, group = [], []
    for line in open(SRC, encoding="utf-8"):
        line = line.strip()
        if line.startswith("@"):  # one or more races side by side, split by ||
            group = []
            for part in line[1:].split("||"):
                title, *cols = [c.strip() for c in part.split("|")]
                # the same race can be continued in a later block
                race = next((r for r in races if r[0] == title), None)
                if race is None:
                    race = (title, cols, {})
                    races.append(race)
                assert race[1] == cols, title
                group.append(race)
        elif line:
            p, *v = line.split()
            assert len(v) == sum(len(r[1]) for r in group), line
            for r in group:
                part, v = v[:len(r[1])], v[len(r[1]):]
                if "-" not in part:
                    assert p not in r[2], (r[0], p)
                    r[2][p] = [int(x) for x in part]
    rows, bad = [], 0
    ballots = {p: v[1] for p, v in races[0][2].items()}
    for n, (title, cols, data) in enumerate(races):
        total = data.pop("T", None)
        for p, v in data.items():
            if len(v) != len(cols) or (n and sum(v) != ballots[p]):
                bad += 1
                print(f"ROW {title} pct {p}: {v} sum {sum(v)} vs ballots {ballots[p]}")
        for i, c in enumerate(cols):
            s = sum(v[i] for v in data.values() if len(v) > i)
            if total is None or s != total[i]:
                bad += 1
                print(f"COLUMN {title} {c}: {s} vs printed {total and total[i]}")
        for p, v in data.items():
            if n == 0:
                rows += [dict(precinct=p, office=c, district="", party="", candidate="", votes=x)
                         for c, x in zip(cols, v)]
                continue
            office, district = normalize_office(title)
            for c, x in zip(cols, v):
                party, _, name = c.partition(" ")
                if party == "U":
                    party, name = "", "Under Votes"
                elif party == "W":
                    party, name = "", "Write-ins" if name == "Not Certified" else name + " (W)"
                rows.append(dict(precinct=p, office=office, district=district, party=party, candidate=name, votes=x))
            rows.append(dict(precinct=p, office=office, district=district, party="", candidate="Over Votes", votes=0))
    rows.sort(key=lambda r: int(r["precinct"]))
    path, n = write_rows("Johnson", rows)
    print(f"Johnson: {len(races) - 1} races, {n} rows, {bad} mismatches -> {path}")


if __name__ == "__main__":
    main()
