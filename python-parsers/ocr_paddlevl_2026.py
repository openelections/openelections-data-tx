#!/usr/bin/env python3
"""OCR scanned result PDFs with the hosted PaddleOCR-VL API (layout parsing to
markdown), saving one markdown file per page.

The whole PDF is submitted as one job; the script polls until it is done and
writes OUT_DIR/<source base>.paddlevl/pNNN.md (plus result.jsonl, the raw
response). A source whose directory already holds result.jsonl is skipped.

The API token is read from the PADDLEOCR_TOKEN environment variable (never
stored in the repo).

Usage:
  PADDLEOCR_TOKEN=... uv run python3 python-parsers/ocr_paddlevl_2026.py OUT_DIR SOURCE.pdf [...]
"""

import json
import os
import sys
import time

import requests

JOB_URL = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"
MODEL = "PaddleOCR-VL-1.8"
OPTIONS = {"useDocOrientationClassify": False, "useDocUnwarping": False, "useChartRecognition": False}


def req(method, url, tries=10, **kw):
    """requests call retried on connection errors: the route to the API host drops
    a fair share of TLS handshakes (connection reset), so fail fast and retry."""
    for k in range(tries):
        try:
            if "files" in kw:  # re-open the upload each attempt
                kw = dict(kw, files={"file": open(kw["files"]["file"].name, "rb")})
            return requests.request(method, url, timeout=(20, 300), **kw)
        except (requests.ConnectionError, requests.Timeout) as e:
            if k == tries - 1:
                raise
            print(f"  retry {k + 1}: {type(e).__name__}", file=sys.stderr)
            time.sleep(3)


def run(pdf, outdir, token):
    base = os.path.splitext(os.path.basename(pdf))[0]
    dest = os.path.join(outdir, base + ".paddlevl")
    if os.path.exists(os.path.join(dest, "result.jsonl")):
        print(f"skip {base} (done)", file=sys.stderr)
        return dest
    headers = {"Authorization": f"bearer {token}"}
    with open(pdf, "rb") as fh:
        r = req("POST", JOB_URL, headers=headers, files={"file": fh},
                data={"model": MODEL, "optionalPayload": json.dumps(OPTIONS)})
    if r.status_code != 200:
        raise SystemExit(f"{base}: submit failed {r.status_code}: {r.text[:300]}")
    job = r.json()["data"]["jobId"]
    print(f"{base}: job {job}", file=sys.stderr)
    while True:
        time.sleep(5)
        d = req("GET", f"{JOB_URL}/{job}", headers=headers).json()["data"]
        if d["state"] == "done":
            url = d["resultUrl"]["jsonUrl"]
            break
        if d["state"] == "failed":
            raise SystemExit(f"{base}: job failed: {d.get('errorMsg')}")
    text = req("GET", url).text
    os.makedirs(dest, exist_ok=True)
    n = 0
    for line in text.strip().splitlines():
        if not line.strip():
            continue
        for res in json.loads(line)["result"]["layoutParsingResults"]:
            n += 1
            with open(os.path.join(dest, f"p{n:03d}.md"), "w", encoding="utf-8") as fh:
                fh.write(res["markdown"]["text"])
    with open(os.path.join(dest, "result.jsonl"), "w", encoding="utf-8") as fh:
        fh.write(text)
    print(f"wrote {dest} ({n} pages)", file=sys.stderr)
    return dest


def main():
    token = os.environ.get("PADDLEOCR_TOKEN")
    if not token:
        raise SystemExit("set PADDLEOCR_TOKEN")
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    for pdf in sys.argv[2:]:
        run(pdf, sys.argv[1], token)


if __name__ == "__main__":
    main()
