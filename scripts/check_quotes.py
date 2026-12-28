#!/usr/bin/env python3
"""Check that every quote in docs/promises.json is present verbatim in the clone.

Usage: python3 scripts/check_quotes.py [--src lab/src]

A quote passes when the clone is at the recorded ref and the quote, with runs of
whitespace collapsed, starts within NEAR lines of the recorded line of the file.
Clones: <src>/<name>, one per repository (names in CLONES below).
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEAR = 3      # the quote must start at most this many lines from "line"
SPAN = 40     # longest quote, in lines
CLONES = {
    "basicmachines-co/basic-memory": "basic-memory",
    "modelcontextprotocol/servers": "mcp",
    "mem0ai/mem0": "mem0",
    "hindsightai/hindsight": "hindsight",
    "getzep/graphiti": "graphiti",
}


def squash(text):
    return " ".join(text.split())


def rev(clone, ref):
    result = subprocess.run(
        ["git", "-C", str(clone), "rev-parse", "--verify", "--quiet", ref + "^{commit}"],
        capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def check(entry, src):
    clone = src / CLONES[entry["repo"]]
    if not clone.is_dir():
        return "no clone"
    head = rev(clone, "HEAD")
    if head is None or rev(clone, entry["ref"]) != head:
        return "clone is not at " + entry["ref"]
    path = clone / entry["file"]
    if not path.is_file():
        return "no such file"
    lines = path.read_text(encoding="utf-8").split("\n")
    quote = squash(entry["quote"])
    for start in range(max(0, entry["line"] - 1 - NEAR), min(len(lines), entry["line"] + NEAR)):
        window = squash("\n".join(lines[start:start + SPAN]))
        at = window.find(quote)
        if 0 <= at <= len(squash(lines[start])):
            return None
    return "quote not found near line"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--src", type=Path, default=ROOT / "lab" / "src")
    args = parser.parse_args()
    entries = json.loads((ROOT / "docs" / "promises.json").read_text(encoding="utf-8"))
    failed = 0
    for entry in entries:
        problem = check(entry, args.src)
        if problem:
            failed += 1
            print("FAIL {system} {topic} {file}:{line}: ".format(**entry) + problem)
    print("{} quotes checked, {} passed, {} failed".format(len(entries), len(entries) - failed, failed))
    return 1 if failed or not entries else 0


if __name__ == "__main__":
    sys.exit(main())
