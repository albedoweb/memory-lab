## Bug Description
`bm_write` answers before the embedding exists (by design, #763). If the server is then signalled, the text is safe but the note can stay without a vector, also after a restart.

## Steps To Reproduce
Scripts below (temporary HOME and config, no LLM).
1. `basic_memory_missing_embedding.py --python VENV/bin/python --stop sigkill`
2. `basic_memory_sdk_client.py --python VENV/bin/python --notes 100 --parallel`

## Expected Behavior
A later start embeds the note. `doctor` says: "A running Basic Memory server finishes this on its own."

## Actual Behavior
One note, signal right after the answer, restart, 30 s. Trials without a vector (a race; rates vary):

| stop | 1.1.0 | main `c5cfec62` |
|---|---|---|
| SIGKILL | 14/15 | 3/10 |
| SIGTERM | 7/15 | 4/10 |
| stdin closed | 0/5 | 0/3 |

The restart repaired none. Default search finds these notes by their own words, not by a paraphrase.

Official Python SDK client (closes stdin, SIGTERM after 2 s), 100 concurrent writes, 3 trials each: 34-37 notes lack vectors at exit on 1.1.0, 65-75 on main; 60 s after a restart, 2-37 and 45-74. Sequential writes on 1.1.0: nothing lost.

## Environment
- macOS 26.7 arm64, Python 3.12.14, SQLite, FastEmbed
- Basic Memory 1.1.0, main `c5cfec62` (includes #2453)

## Additional Context
`basic-memory reindex --embeddings` repairs it. Related: #2417 (different cause), #1605. Not tested: Linux, real hosts.

## Possible Solution
At startup, also queue notes without ready vectors and without a `vector_sync_deferred_at` marker.

<details><summary>basic_memory_missing_embedding.py</summary>

```python
#!/usr/bin/env python3
"""basic-memory: a note stays without an embedding if the stdio server is signalled right after a write.

    python3 basic_memory_missing_embedding.py --python VENV/bin/python --stop sigterm --trials 5

VENV has basic-memory installed (POSIX). Each trial: fresh store, start `basic-memory mcp`, bm_write one note,
stop the server as soon as the answer arrives (close = close stdin and wait), start it again, wait 30 s, look for
the note's vector, search for it, run `basic-memory doctor`. HOME, config, notes and model cache are temporary.
"""
import argparse
import json
import os
import pwd
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

TITLE = "Greenhouse thermostat"
TEXT = ("The greenhouse thermostat was recalibrated on Tuesday. Tomato seedlings had been wilting because the "
        "sensor read four degrees low. Marta replaced the battery and moved the probe away from the window.")
OWN_WORDS = "greenhouse thermostat recalibrated seedlings"
PARAPHRASE = "young plants drooping due to faulty temperature gauge"  # shares no word with the note

DRY_RUN = """
import json
from importlib.metadata import version
from pathlib import Path
from basic_memory.config import APP_DATABASE_NAME, BasicMemoryConfig, resolve_data_dir
from basic_memory.config_models import default_fastembed_cache_dir
c = BasicMemoryConfig(); d = resolve_data_dir()
print(json.dumps({"version": version("basic-memory"), "database_url": c.database_url, "home": str(Path.home()),
    "config_dir": str(d), "database": str(d / APP_DATABASE_NAME), "cache": default_fastembed_cache_dir(),
    "projects": [p.path for p in c.projects.values()]}))
"""


class Store:
    """One throwaway HOME, config folder and notes folder. Refuses to go on if basic-memory would leave it."""

    def __init__(self, root, python, cache, offline=True):
        self.root = root.resolve()
        self.bin = Path(python).parent / "basic-memory"
        real_home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
        for theirs in (real_home / ".basic-memory", real_home / "basic-memory"):
            if self.root.is_relative_to(theirs.resolve()):
                raise SystemExit(f"refused: temporary folder is inside {theirs}")
        home, config, notes = self.root / "home", self.root / "config", self.root / "notes"
        for folder in (home / "tmp", config, notes):
            folder.mkdir(parents=True, exist_ok=True)
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home / "tmp"), "LANG": "en_US.UTF-8",
                    "BASIC_MEMORY_CONFIG_DIR": str(config), "BASIC_MEMORY_HOME": str(notes),
                    "FASTEMBED_CACHE_PATH": str(cache), "BASIC_MEMORY_NO_PROMOS": "1",
                    "BASIC_MEMORY_AUTO_UPDATE": "false", "DO_NOT_TRACK": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
        if offline:
            self.env["HF_HUB_OFFLINE"] = "1"  # the model is already in the cache
        out = subprocess.run([python, "-I", "-c", DRY_RUN], env=self.env, cwd=self.root, capture_output=True,
                             text=True, timeout=120, check=True)
        info = json.loads(out.stdout.splitlines()[-1])
        used = [info["home"], info["config_dir"], info["database"], info["cache"], *info["projects"]]
        allowed = (self.root, Path(cache).resolve())
        if info["database_url"] or any(not any(Path(p).resolve().is_relative_to(a) for a in allowed) for p in used):
            raise SystemExit(f"refused, not isolated: {info}")
        self.version, self.db = info["version"], Path(info["database"])

    def missing(self):
        """(notes in the database, notes that lack a ready vector)."""
        con = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True, timeout=10)
        try:
            rows = con.execute(
                "SELECT COUNT(c.id), COUNT(CASE WHEN c.embedding_status='ready' AND v.rowid IS NOT NULL THEN 1 END)"
                " FROM entity e LEFT JOIN search_vector_chunks c ON c.entity_id=e.id"
                " LEFT JOIN search_vector_embeddings_rowids v ON v.rowid=c.id GROUP BY e.id").fetchall()
        except sqlite3.OperationalError:  # vector tables not created yet
            rows = [(0, 0)] * con.execute("SELECT COUNT(*) FROM entity").fetchone()[0]
        finally:
            con.close()
        return len(rows), sum(1 for chunks, ready in rows if not chunks or ready < chunks)


class Server:
    """`basic-memory mcp` over stdio, one JSON-RPC message per line."""

    def __init__(self, store):
        with open(store.root / "server.stderr", "ab") as err:
            self.p = subprocess.Popen([store.bin, "mcp"], env=store.env, cwd=store.root, text=True,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err)
        self.n = 0
        hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "repro", "version": "0"}}
        self.request("initialize", hello)
        self.send({"method": "notifications/initialized"})

    def send(self, message):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.p.stdin.flush()

    def request(self, method, params):
        self.n += 1
        self.send({"id": self.n, "method": method, "params": params})
        for line in self.p.stdout:
            message = json.loads(line)
            if message.get("id") == self.n and "method" not in message:
                if "error" in message or message["result"].get("isError"):
                    raise RuntimeError(f"{method} failed: {line[:800]}")
                return message["result"]
        raise RuntimeError(f"server closed stdout during {method}, exit {self.p.wait()}")

    def tool(self, name, **arguments):
        result = self.request("tools/call", {"name": name, "arguments": {"project": "main", **arguments}})
        return "".join(c.get("text", "") for c in result["content"])

    def found(self, query):
        hits = json.loads(self.tool("bm_search", query=query, output_format="json"))["results"]
        return any(h.get("title") == TITLE for h in hits)

    def stop(self, how):
        """Returns (exit code, negative = signal; seconds until exit)."""
        start = time.monotonic()
        if how == "close":
            self.p.stdin.close()
        else:
            self.p.send_signal(signal.SIGTERM if how == "sigterm" else signal.SIGKILL)
        return self.p.wait(120), time.monotonic() - start


def doctor(store):
    out = subprocess.run([store.bin, "doctor", "--json"], env=store.env, cwd=store.root, capture_output=True,
                         text=True, timeout=300, stdin=subprocess.DEVNULL)  # exit code is reported below
    report = json.loads(out.stdout[out.stdout.index("{"):])
    said = [f"{f['severity']}: {f['summary']}" for p in report["projects"] for f in p["findings"]]
    if report["has_errors"] or out.returncode:
        said.append(f"has_errors={report['has_errors']} exit={out.returncode}")
    return said


def trial(store, how):
    server = Server(store)
    server.tool("bm_write", title=TITLE, directory="facts", content=TEXT)
    code, seconds = server.stop(how)
    at_death = store.missing()[1]
    server = Server(store)  # if this script fails from here on, the server exits when its stdin closes
    time.sleep(30)
    row = {"exit": code, "exit_s": round(seconds, 2), "vector_at_death": not at_death,
           "vector_after_restart": not store.missing()[1], "search_own_words": server.found(OWN_WORDS),
           "search_paraphrase": server.found(PARAPHRASE), "doctor": doctor(store)}
    server.stop("close")
    return row


def prepare_cache(work, python, source):
    """Copy the given model cache, or let basic-memory download the model by saving one note."""
    cache = work / "model-cache"
    if source:
        shutil.copytree(Path(source).expanduser(), cache, symlinks=True)
    else:
        cache.mkdir()
        store = Store(work / "download", python, cache, offline=False)
        server = Server(store)
        server.tool("bm_write", title=TITLE, directory="facts", content=TEXT)
        server.stop("close")
        if store.missing() != (1, 0):
            raise SystemExit(f"model download failed, see the logs under {store.root}")
    return cache


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", required=True, help="python of an environment with basic-memory")
    parser.add_argument("--stop", required=True, choices=["sigterm", "sigkill", "close"])
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--model-cache", help="copy an existing FastEmbed cache instead of downloading")
    parser.add_argument("--keep", action="store_true", help="keep the temporary stores")
    args = parser.parse_args()
    python = os.path.abspath(os.path.expanduser(args.python))  # not resolve(): keep the venv's symlink
    work = Path(tempfile.mkdtemp(prefix="bm-repro-")).resolve()
    rows = []
    try:
        cache = prepare_cache(work, python, args.model_cache)
        for i in range(1, args.trials + 1):
            try:
                store = Store(work / f"trial{i}", python, cache)
                rows.append(trial(store, args.stop))
                print(f"trial {i} (basic-memory {store.version}, {args.stop}): {json.dumps(rows[-1])}", flush=True)
            except Exception as error:
                print(f"trial {i}: ERROR {error!r}", flush=True)
        keys = ("vector_at_death", "vector_after_restart", "search_own_words", "search_paraphrase")
        counts = ", ".join(f"{k} {sum(r[k] for r in rows)}/{len(rows)}" for k in keys)
        said = sum(any("catching up" in s or "embedding" in s for s in r["doctor"]) for r in rows)
        print(f"SUMMARY stop={args.stop}: {counts}, doctor mentions it {said}/{len(rows)},"
              f" errors {args.trials - len(rows)}")
    finally:
        if args.keep:
            print(f"kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
```
</details>

<details><summary>basic_memory_sdk_client.py</summary>

```python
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
```
</details>
