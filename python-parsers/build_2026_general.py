#!/usr/bin/env python3
"""Rebuild every 2026 general (November 3, 2026) county precinct file from its
source in ~/code/openelections-sources-tx/2026/general, then fill missing
party labels.

Each county is listed under the parser that handles its source format. Source
files are found by the county name ('2026 <County> County, TX
precinct-level results*'); multi-part sources (Harris) are passed together.

Usage:
  uv run python3 python-parsers/build_2026_general.py [COUNTY ...] [--jobs 8] [--no-party-fill]
"""

import argparse
import glob
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.expanduser("~/code/openelections-sources-tx/2026/general")
OCR = os.path.join(HERE, "ocr_txt", "2026_general")

# parser script -> (counties, takes -c COUNTY, extra args, env)
JOBS = [
    ("parse_2026_general_hart.py", [
        "Aransas", "Archer", "Bandera", "Brazoria", "Callahan", "Cass", "Chambers", "Cherokee",
        "Comanche", "Dawson", "Delta", "Ector", "Gillespie", "Gray", "Hale", "Harris", "Harrison",
        "Hays", "Hidalgo", "Hopkins", "Hudspeth", "Jack", "Jim Wells", "Karnes", "Kerr", "Kimble",
        "Liberty", "Lipscomb", "Live Oak", "Lubbock", "Madison", "Matagorda", "McCulloch",
        "McLennan", "Medina", "Nacogdoches", "Potter", "Red River", "Refugio", "Roberts",
        "Runnels", "Taylor", "Tom Green", "Upshur", "Uvalde", "Wise", "Coryell", "La Salle",
        "Marion", "Montgomery", "Polk", "San Patricio", "Young"], True, [], {}),
    ("parse_2026_general_hart_canvass.py", [
        "DeWitt", "Gaines", "Llano", "Palo Pinto", "Randall", "San Jacinto", "Van Zandt",
        "Waller", "Fannin", "Nueces"], True, [], {}),
    ("parse_2026_general_electionware.py", [
        "Anderson", "Bell", "Bowie", "Calhoun", "Camp", "Clay", "Collin", "Comal", "Cooke",
        "El Paso", "Fayette", "Hemphill", "Henderson", "Houston", "Howard", "Hutchinson", "Jasper",
        "Jeff Davis", "Jones", "Limestone", "Navarro", "Oldham", "Reeves", "Sherman", "Starr",
        "Sutton", "Walker", "Washington", "Wilson", "Armstrong", "Bexar", "Gonzales",
        "Pecos"], True, [], {}),
    ("parse_2026_general_electionware.py", ["Atascosa"], True, ["--merge-dups"], {}),
    ("parse_2026_general_electionware.py", ["Smith"], True, [], {"REBUILD_CHARS": "1"}),
    ("parse_2026_general_xlsx_ew.py", [
        "Bastrop", "Fort Bend", "Galveston", "Gregg", "Hood", "Kendall", "Parker", "Rockwall",
        "Travis", "Jefferson", "Kaufman", "Midland", "Rusk", "Victoria", "Williamson"], True, [], {}),
    ("parse_2026_general_custom_table_xlsx.py", ["Ellis"], True, [], {}),
    ("parse_2026_general_custom_table_pdf.py", ["Caldwell", "Grayson"], True, [], {}),
    # scanned PDFs: PaddleOCR text (ocr_2026.py, DESKEW=1 ABS_COLS=1 --formfeed), then ocr_cleanup
    ("parse_2026_general_electionware.py", ["Briscoe", "Ochiltree", "Stonewall", "Blanco", "Edwards", "Somervell", "Fisher", "Mitchell", "Winkler", "Lynn", "Moore", "Parmer", "Nolan", "Scurry", "Kenedy", "Bosque", "Leon", "Kleberg", "Austin", "Colorado", "Bailey"], True, [], {"OCR": "1"}),
    # scanned Hart 'Precinct Results Report' PDFs, same OCR text + cleanup
    ("parse_2026_general_hart_ocr.py", ["Irion", "Jim Hogg", "Dickens", "Brown"], True, [], {"OCR": "1"}),
    ("parse_2026_general_brewster.py", ["Brewster"], False, [], {}),
    ("parse_2026_general_childress.py", ["Childress"], False, [], {}),
    ("parse_2026_general_collingsworth.py", ["Collingsworth"], False, [], {}),
    ("parse_2026_general_denton.py", ["Denton"], False, [], {}),
    ("parse_2026_general_denton.py", ["Hunt"], False, [], {"COUNTY_LAST": "1"}),
    ("parse_2026_general_franklin.py", ["Franklin"], False, [], {}),
    ("parse_2026_general_glasscock.py", ["Glasscock"], False, [], {}),
    ("parse_2026_general_newton.py", ["Newton"], False, [], {}),
    ("parse_2026_general_terrell.py", ["Terrell"], False, [], {}),
    ("parse_2026_general_trinity.py", ["Trinity"], False, [], {}),
    # scanned reports with their own parser, from the OCR text or its boxes (no ocr_cleanup)
    ("parse_2026_general_loving.py", ["Loving"], False, [], {"OCR_FILE": ".ocr.txt"}),
    ("parse_2026_general_panola.py", ["Panola"], False, [], {"OCR_FILE": ".items.json"}),
    # scanned reports transcribed from their page images into vision_txt/
    ("parse_2026_general_johnson.py", ["Johnson"], False, [], {"VISION": "1"}),
    ("parse_2026_vision.py", ["Dimmit", "Garza", "Hardeman", "Lampasas", "Lavaca", "Milam", "Mills",
        "Rains", "Sabine", "Ward"], False, [], {"VISION": "1"}),
]


# source files whose names misspell the county
FILE_NAME = {}


def sources(county):
    name = FILE_NAME.get(county, f"{county} County")
    files = sorted(glob.glob(os.path.join(SRC, f"2026 {name}, TX precinct-level results*")))
    if not files:
        raise SystemExit(f"no source for {county}")
    return files


def ocr_sources(county):
    """Per source: its PaddleOCR text (.ocr.txt), or a directory of page JSON
    transcribed by Claude (.claude/, ocr_claude_2026.py's schema) when that exists."""
    bases = [os.path.join(OCR, os.path.splitext(os.path.basename(f))[0]) for f in sources(county)]
    files = [b + ".claude" if os.path.isdir(b + ".claude") else b + ".ocr.txt" for b in bases]
    missing = [f for f in files if not os.path.exists(f)]
    if missing:
        raise SystemExit(f"OCR text missing for {county}: run ocr_2026.py first ({missing[0]})")
    return files


def run(job):
    script, county, takes_c, extra, env = job
    env = dict(env)
    ocr = env.pop("OCR", None)
    ocr_file = env.pop("OCR_FILE", None)
    vision = env.pop("VISION", None)
    county_last = env.pop("COUNTY_LAST", None)
    cmd = ["uv", "run", "python3", os.path.join(HERE, script)]
    if takes_c:
        cmd += ["-c", county]
    if ocr:
        files = ocr_sources(county)
    elif ocr_file:
        files = [os.path.join(OCR, os.path.splitext(os.path.basename(f))[0]) + ocr_file for f in sources(county)]
    elif vision:
        files = [os.path.join(HERE, "vision_txt", county.lower().replace(" ", "_") + "_general_2026.txt")]
    else:
        files = sources(county)
    cmd += extra + files + ([county] if county_last else [])
    r = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, **env})
    out = (r.stdout + r.stderr).strip().splitlines()
    if ocr and r.returncode == 0:
        slug = county.lower().replace(" ", "_")
        csv_path = os.path.join(HERE, "..", "2026", "counties", f"20261103__tx__general__{slug}__precinct.csv")
        c = subprocess.run(["uv", "run", "python3", os.path.join(HERE, "ocr_cleanup_2026.py"), csv_path],
                           capture_output=True, text=True)
        out += (c.stdout + c.stderr).strip().splitlines()[-1:]
    status = "OK " if r.returncode == 0 else "ERR"
    return f"{status} {county}: {out[-1] if out else ''}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("counties", nargs="*")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--no-party-fill", action="store_true")
    a = ap.parse_args()
    want = {c.lower() for c in a.counties}
    jobs = [(s, c, t, e, env) for s, cs, t, e, env in JOBS for c in cs
            if not want or c.lower() in want]
    # largest sources first so they don't finish last
    jobs.sort(key=lambda j: -sum(os.path.getsize(f) for f in sources(j[1])))
    failed = 0
    with ThreadPoolExecutor(a.jobs) as ex:
        for line in ex.map(run, jobs):
            print(line, flush=True)
            failed += line.startswith("ERR")
    if not a.no_party_fill:
        subprocess.run(["uv", "run", "python3", os.path.join(HERE, "fill_party_2026_general.py")])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
