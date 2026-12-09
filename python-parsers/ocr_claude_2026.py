#!/usr/bin/env python3
"""Transcribe scanned Hart InterCivic 'Precinct Results Report' pages with
Claude's vision model (claude-opus-5-5) into structured JSON, one file per page.

Each page is rendered with pdftoppm and sent as an image with a JSON schema
(structured outputs), so every response parses. Results are cached in
OUT_DIR/<source base>.claude/pNNN.json; pages already done are skipped, so an
interrupted run resumes where it stopped. parse_2026_general_hart_ocr.py
reads the directory and checks every number with the report's own arithmetic.

Credentials: the zero-argument Anthropic client (ANTHROPIC_API_KEY, or an
`ant auth login` profile).

Usage:
  uv run python3 python-parsers/ocr_claude_2026.py [--workers 4] [--dpi 150] [--pages A:B] OUT_DIR SOURCE.pdf [...]
"""

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed

import anthropic

MODEL = "claude-opus-5-5"

NULLABLE_INT = {"type": ["integer", "null"]}
COUNTS = {"type": "array", "items": NULLABLE_INT}
SCHEMA = {
    "type": "object",
    "properties": {
        "precinct": {"type": "string"},
        "ballots_cast": NULLABLE_INT,
        "registered_voters": NULLABLE_INT,
        "races": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "columns": {"type": "array", "items": {"type": "string"}},
                    "candidates": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "party": {"type": "string"},
                                "votes": COUNTS,
                            },
                            "required": ["name", "party", "votes"],
                            "additionalProperties": False,
                        },
                    },
                    "cast_votes": COUNTS,
                    "undervotes": COUNTS,
                    "overvotes": COUNTS,
                },
                "required": ["title", "columns", "candidates", "cast_votes", "undervotes", "overvotes"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["precinct", "ballots_cast", "registered_voters", "races"],
    "additionalProperties": False,
}

PROMPT = """This is one scanned page of a county "Precinct Results Report" from the November 3, 2026 Texas general election (Hart InterCivic format). Transcribe it exactly into the JSON schema.

- precinct: the precinct label in the shaded band below the page header (e.g. "100"), as printed.
- ballots_cast / registered_voters: from the band text "N of M registered voters" (N = ballots_cast, M = registered_voters); null if not readable.
- races: every race on the page, in order. title: the race title exactly as printed (join a title wrapped over two lines with a space). If the page begins with rows of a race whose title is on the previous page, use "" for title.
- columns: the vote-count column headings in order, exactly as printed, ending with "Total" (e.g. ["Absentee Voting", "Early Voting", "Election Day Voting", "Total"]).
- candidates: one entry per candidate row: name exactly as printed (keep capitalization, initials, quotes and suffixes), party code as printed ("" if none), votes = the vote COUNT in each column, in column order. Ignore the percentage next to each count.
- cast_votes, undervotes, overvotes: the counts on the "Cast Votes:", "Undervotes:" and "Overvotes:" rows, in column order.
- Use null for a count you cannot read. Never guess a number and never compute one from the others: transcribe only what is printed.
"""


def client():
    return anthropic.Anthropic()


def transcribe(cl, png):
    with open(png, "rb") as fh:
        data = base64.standard_b64encode(fh.read()).decode()
    resp = cl.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # a policy decline is re-run on a fallback model in the same call
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}},
            {"type": "text", "text": PROMPT},
        ]}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"refused: {resp.stop_details}")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("output truncated (max_tokens)")
    text = next(b.text for b in resp.content if b.type == "text")
    out = json.loads(text)
    out["_usage"] = {"input": resp.usage.input_tokens, "output": resp.usage.output_tokens, "model": resp.model}
    return out


def run(pdf, outdir, dpi, workers, pages=None):
    base = os.path.splitext(os.path.basename(pdf))[0]
    cache = os.path.join(outdir, base + ".claude")
    os.makedirs(cache, exist_ok=True)
    cl = client()
    with tempfile.TemporaryDirectory() as tmp:
        cmd = ["pdftoppm", "-png", "-r", str(dpi)]
        if pages:
            cmd += ["-f", str(pages[0]), "-l", str(pages[1])]
        subprocess.run(cmd + [pdf, os.path.join(tmp, "p")], check=True, capture_output=True)
        pngs = sorted(f for f in os.listdir(tmp) if f.endswith(".png"))
        todo = []
        for f in pngs:
            n = int(f.rsplit("-", 1)[1].split(".")[0])
            dest = os.path.join(cache, f"p{n:03d}.json")
            if not os.path.exists(dest):
                todo.append((os.path.join(tmp, f), dest))
        print(f"{base}: {len(pngs)} pages, {len(todo)} to transcribe", file=sys.stderr)
        failed = 0
        tokens = [0, 0]
        with ThreadPoolExecutor(workers) as ex:
            futs = {ex.submit(transcribe, cl, png): dest for png, dest in todo}
            for fut in as_completed(futs):
                dest = futs[fut]
                try:
                    out = fut.result()
                except Exception as e:  # report and go on; a rerun retries only the missing pages
                    failed += 1
                    print(f"  FAILED {os.path.basename(dest)}: {e}", file=sys.stderr)
                    continue
                tokens[0] += out["_usage"]["input"]
                tokens[1] += out["_usage"]["output"]
                with open(dest, "w") as fh:
                    json.dump(out, fh, indent=1)
        print(f"wrote {cache} ({failed} failed; {tokens[0]} input / {tokens[1]} output tokens)", file=sys.stderr)
    return cache


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--pages", help="A:B page range (1-based, inclusive)")
    ap.add_argument("outdir")
    ap.add_argument("pdfs", nargs="+")
    a = ap.parse_args()
    pages = tuple(int(x) for x in a.pages.split(":")) if a.pages else None
    for pdf in a.pdfs:
        run(pdf, a.outdir, a.dpi, a.workers, pages)


if __name__ == "__main__":
    main()
