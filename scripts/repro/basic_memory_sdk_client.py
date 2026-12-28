#!/usr/bin/env python3
"""basic-memory with the official MCP Python SDK client: are embeddings cut off when the client leaves?

    python3 basic_memory_sdk_client.py --python VENV/bin/python --notes 30 --trials 5

VENV has basic-memory installed (it brings the `mcp` package; this script re-runs itself with that python).
Each trial: fresh store, `async with stdio_client(...)` and `ClientSession` with the SDK's own shutdown
timeouts, bm_write N notes one after another (--parallel: all at once), leave the context right after the last answer. Then count the
notes without a vector, start the server again for 60 s and count again. Temporary HOME, config and notes;
your ~/.basic-memory and ~/basic-memory are not used. Needs basic_memory_missing_embedding.py beside it.
"""
import argparse
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from basic_memory_missing_embedding import Store, prepare_cache

THINGS = ["boiler", "gutter", "water pump", "roof hatch", "fuse box", "garden gate", "freezer", "chimney",
          "stair rail", "cellar window"]
PLACES = ["north wing", "workshop", "boathouse", "guest flat", "tool shed"]
PEOPLE = ["Marta", "Oskar", "Priya", "Jonas", "Leila", "Tom", "Ines"]


def note(i):
    thing, place, person = THINGS[i % len(THINGS)], PLACES[i // 10 % len(PLACES)], PEOPLE[i % len(PEOPLE)]
    return {"project": "main", "title": f"Log {i:03d} {thing}", "directory": "facts", "content":
            f"The {thing} in the {place} was inspected during round {i}. {person} found a loose fitting and "
            f"tightened it on the spot. A replacement part has been ordered from the usual supplier. "
            f"{person} will look at the {thing} again in {i % 6 + 2} weeks and record the result here."}


async def run(store, notes=(), idle=0, parallel=False):
    """One client session, as in the SDK's documentation; returns what happened to the server process."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client import stdio

    seen = {}
    spawn = stdio._create_platform_compatible_process

    async def remember(*a, **kw):  # observation only: keep the process object to read its exit code
        seen["process"] = await spawn(*a, **kw)
        return seen["process"]

    stdio._create_platform_compatible_process = remember
    params = StdioServerParameters(command=str(store.bin), args=["mcp"], env=store.env, cwd=store.root)
    try:
        with open(store.root / "server.stderr", "a") as errlog:
            async with stdio.stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    await session.list_tools()  # as a host does; else the first call_tool asks for it after its answer
                    started = time.monotonic()
                    calls = [session.call_tool("bm_write", note(i)) for i in notes]
                    results = await asyncio.gather(*calls) if parallel else [await call for call in calls]
                    errors = [result.content for result in results if result.is_error]
                    if errors:
                        raise RuntimeError(f"{len(errors)} bm_write calls failed: {errors[0]}")
                    seen["writing_s"] = round(time.monotonic() - started, 1)
                    await asyncio.sleep(idle)
                    seen["missing_before_leaving"] = store.missing()[1] if store.db.exists() else None
                    left = time.monotonic()
        seen["exit_s"] = round(time.monotonic() - left, 2)
        seen["exit"] = seen.pop("process").returncode  # negative = killed by that signal
    finally:
        stdio._create_platform_compatible_process = spawn
    return seen


def trial(store, count, parallel):
    first = asyncio.run(run(store, range(count), parallel=parallel))
    total, at_death = store.missing()
    again = asyncio.run(run(store, idle=60))
    return {"notes": total, "writing_s": first["writing_s"],
            "no_vector_before_leaving": first["missing_before_leaving"], "exit_s": first["exit_s"],
            "exit": first["exit"], "no_vector_at_death": at_death,
            "no_vector_after_restart": store.missing()[1], "restart_exit": again["exit"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", required=True, help="python of an environment with basic-memory")
    parser.add_argument("--notes", type=int, default=10)
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--parallel", action="store_true", help="send the N writes at once, not one after another")
    parser.add_argument("--model-cache", help="copy an existing FastEmbed cache instead of downloading")
    parser.add_argument("--keep", action="store_true", help="keep the temporary stores")
    args = parser.parse_args()
    python = os.path.abspath(os.path.expanduser(args.python))
    if os.path.abspath(sys.executable) != python:
        os.execv(python, [python, os.path.abspath(__file__), *sys.argv[1:]])
    work = Path(tempfile.mkdtemp(prefix="bm-repro-")).resolve()
    try:
        cache = prepare_cache(work, python, args.model_cache)
        for i in range(1, args.trials + 1):
            try:
                store = Store(work / f"trial{i}", python, cache)
                row = trial(store, args.notes, args.parallel)
                print(f"trial {i} (basic-memory {store.version}, N={args.notes}{', parallel' if args.parallel else ''}): {json.dumps(row)}", flush=True)
            except Exception as error:
                print(f"trial {i} (N={args.notes}): ERROR {error!r}", flush=True)
    finally:
        if args.keep:
            print(f"kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
