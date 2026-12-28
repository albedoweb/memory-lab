#!/usr/bin/env python3
"""Count the cells of the memory table from records/ (verdict.json of each run). Prints Markdown."""
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "records"
SERIES = ["night-1", "night-2", "night-3", "night-4", "night-5", "size-1", "size-2", "size-3"]


def read(folder, name):
    plain = folder / name
    return json.loads(plain.read_text() if plain.exists() else gzip.decompress((folder / (name + ".gz")).read_bytes()))


def replaced(series, system, test, facts):
    """Runs kept in records/ but not counted (records/README.md says why)."""
    return ((series == "night-1" and system in ("mcp-memory", "basic-memory") and test in ("1a", "1b"))
            or (series == "size-1" and system in ("mem0", "hindsight") and facts == 10000))


cells, versions, where, words = defaultdict(Counter), defaultdict(set), defaultdict(set), set()
total = skipped = 0
for series in SERIES:
    for folder in sorted((ROOT / series).iterdir()):
        if not folder.is_dir():
            continue
        run, verdict = (read(folder, n) for n in ("run.json", "verdict.json"))
        total += 1
        system, test, facts = run["system"], run["test"], run["settings"].get("facts")
        if replaced(series, system, test, facts):
            skipped += 1
            continue
        if series == "size-3":
            system += " (default reranker)"
        name = f"{test}/{facts}" if test == "7" else test
        kind = "control" if run["control"] else "fault"
        said = verdict["verdict"] + (" [refused]" if verdict.get("refused") else "")
        said += " [no vector after]" if verdict.get("meaning_missing") else ""
        cells[system, name, kind][said] += 1
        versions[system].add(run["version"])
        where[system, name].add(series)
print(f"{total} runs, {skipped} replaced, {total - skipped} counted here\n")
for system in sorted(versions):
    print(f"## {system} {sorted(map(str, versions[system]))}")
    for name in sorted({n for s, n, _ in cells if s == system}):
        print(f"{name:8} fault {dict(cells[system, name, 'fault'])}  control {dict(cells[system, name, 'control'])}  {sorted(where[system, name])}")
