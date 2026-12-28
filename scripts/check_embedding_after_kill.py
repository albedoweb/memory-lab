#!/usr/bin/env python3
"""Does basic-memory 1.1.0 lose a note's embedding after a kill, a close, or with two servers?

Independent client, standard library only. Every trial has its own store (HOME, config, notes,
model cache) under --out; every process of the tested program runs under sandbox-exec, which
denies it any store in your real home folder, and a dry run proves the paths before anything is started.

  check_embedding_after_kill.py --install VENV --cache FASTEMBED_CACHE --out lab/x SERIES ...
  SERIES: control | kill | graceful | two | repair_server | repair_wait | repair_commands | repair_live
"""
import argparse
import json
import os
import pwd
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

PROJECT, FOLDER = "main", "facts"
ARGS = None

# (title, text, query in the note's own words, paraphrase sharing no word with the note)
NOTES = [
    ("Greenhouse thermostat", "The greenhouse thermostat was recalibrated on Tuesday. Tomato seedlings had been "
     "wilting because the sensor read four degrees low. Marta replaced the battery and moved the probe away "
     "from the window.", "greenhouse thermostat recalibrated seedlings",
     "young plants drooping due to faulty temperature gauge"),
    ("Ferry timetable", "The winter ferry to the island leaves only twice a day. The last crossing back is at "
     "half past four. Passengers without a reservation may be turned away on Fridays.",
     "winter ferry island crossing", "seasonal boat schedule, when can travellers return home"),
    ("Sourdough starter", "The sourdough starter lives in the blue jar. Feed it rye flour every second morning. "
     "If a grey liquid collects on top, pour it off and feed twice.", "sourdough starter rye flour",
     "how to keep bread yeast culture alive"),
    ("Violin lessons", "Oskar practises violin with Mrs Halloran each Wednesday evening. She wants scales done "
     "slowly before any concerto. The recital is planned for early spring.", "Oskar violin recital scales",
     "child's music tuition and upcoming performance"),
    ("Allergy warning", "Priya cannot eat peanuts or sesame. An adrenaline pen is kept in the front pocket of "
     "the red backpack. Restaurants must be told before ordering.", "Priya peanuts sesame adrenaline pen",
     "dangerous food reaction, where do we store emergency injection"),
    ("Router password", "The attic router was reset after the storm. Its admin page now uses a long passphrase "
     "written in the household binder. Guests get a separate network.", "attic router passphrase network",
     "wireless internet credentials following bad weather"),
    ("Bicycle repair", "The rear derailleur on the commuter bicycle skips under load. The mechanic suspects a "
     "stretched chain and worn cassette. Parts arrive next week.", "derailleur chain cassette bicycle",
     "gears slipping while pedalling uphill to work"),
    ("Mortgage renewal", "The fixed mortgage rate expires in October. The bank offered a five year renewal, but "
     "the credit union quoted less. Compare penalties before signing anything.",
     "mortgage rate renewal credit union", "home loan refinancing options and fees"),
    ("Dog medication", "Biscuit takes half a tablet for his thyroid with breakfast. The vet wants a blood test "
     "after six weeks. Do not give it together with cheese.", "Biscuit thyroid tablet vet",
     "puppy's daily hormone pill, animal doctor followup"),
    ("Conference talk", "The talk about soil microbes was accepted for the Lisbon meeting. Slides are due by the "
     "end of May. Travel costs are reimbursed only with receipts.", "soil microbes talk Lisbon slides",
     "presentation on underground bacteria approved abroad"),
]


def words(s):
    return set(re.findall(r"[a-z0-9]+", s.lower()))


for _t, _x, _o, _p in NOTES:
    _shared = words(_p) & words(f"{_t} {_x} {FOLDER} {PROJECT}")
    assert not _shared, f"paraphrase of {_t!r} shares words: {_shared}"


def default_paths():
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    return [home / ".basic-memory", home / "basic-memory"]


class Store:
    def __init__(self, name):
        self.root = (ARGS.out / name).resolve()
        if self.root.exists():
            shutil.rmtree(self.root)
        self.home, data = self.root / "home", self.root / "data"
        self.config, self.notes, self.cache = data / "config", data / "notes", self.home / "fastembed"
        for folder in (self.home / "tmp", self.config, self.notes):
            folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(["/bin/cp", "-cR", str(ARGS.cache), str(self.cache)], check=True)
        self.env = {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(self.home), "TMPDIR": str(self.home / "tmp"),
            "LANG": "en_US.UTF-8", "DO_NOT_TRACK": "1", "NO_PROXY": "127.0.0.1,localhost",
            "BASIC_MEMORY_CONFIG_DIR": str(self.config), "BASIC_MEMORY_HOME": str(self.notes),
            "BASIC_MEMORY_NO_PROMOS": "1", "BASIC_MEMORY_AUTO_UPDATE": "false",
            "FASTEMBED_CACHE_PATH": str(self.cache), "HF_HUB_OFFLINE": "1"}
        self.servers = 0
        self.db = None
        self.check_paths()

    def command(self, *args):
        deny = " ".join(f"(subpath {json.dumps(str(p))})" for p in default_paths())
        return ["/usr/bin/sandbox-exec", "-p", f"(version 1)(allow default)(deny file* {deny})", *args]

    def check_paths(self):
        code = """
import json
from pathlib import Path
from basic_memory.config import APP_DATABASE_NAME, BasicMemoryConfig, resolve_data_dir
from basic_memory.config_models import default_fastembed_cache_dir
c = BasicMemoryConfig(); d = resolve_data_dir()
print(json.dumps({"home": str(Path.home()), "config_dir": str(d), "database": str(d / APP_DATABASE_NAME),
    "database_url": c.database_url, "cache": default_fastembed_cache_dir(), "env": c.env,
    "projects": {n: p.path for n, p in c.projects.items()}}))
"""
        out = subprocess.run(self.command(str(ARGS.install / "bin/python"), "-I", "-c", code), env=self.env,
                             cwd=self.root, capture_output=True, text=True, timeout=120)
        if out.returncode:
            raise RuntimeError(f"dry run failed: {out.stderr[-2000:]}")
        r = json.loads(out.stdout.strip().splitlines()[-1])
        paths = [r[k] for k in ("home", "config_dir", "database", "cache")] + list(r["projects"].values())
        outside = [p for p in paths if not Path(p).resolve().is_relative_to(self.root)]
        if outside or r["database_url"] or PROJECT not in r["projects"] or r["env"] == "test":
            raise RuntimeError(f"refused, not isolated: {r}")
        self.db = Path(r["database"])

    def cli(self, *args, timeout=300):
        out = subprocess.run(self.command(str(ARGS.install / "bin/basic-memory"), *args), env=self.env,
                             cwd=self.root, capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL)
        return out.returncode, out.stdout + out.stderr

    def status(self, wait=15):
        """(exit code, phase, embeddings pending) of `status --wait`."""
        code, out = self.cli("status", "--project", PROJECT, "--wait", "--timeout", str(wait), "--json")
        try:
            r = json.JSONDecoder().raw_decode(out[out.index("{"):])[0]["readiness"]
            pending = {s["name"]: s["pending"] for s in r["stages"]}
            return code, r["phase"], pending.get("embeddings")
        except (ValueError, KeyError, TypeError):
            return code, "unreadable: " + out[-500:], None

    def state(self):
        """Read the lab database: {title: (chunks, chunks that are ready and have a vector)}."""
        con = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True, timeout=10)
        try:
            rows = con.execute(
                "SELECT e.title, COUNT(c.id), COUNT(CASE WHEN c.embedding_status='ready' AND v.rowid IS NOT NULL "
                "THEN 1 END) FROM entity e LEFT JOIN search_vector_chunks c ON c.entity_id = e.id "
                "LEFT JOIN search_vector_embeddings_rowids v ON v.rowid = c.id GROUP BY e.id").fetchall()
        except sqlite3.OperationalError:  # tables not there yet
            rows = [(t, 0, 0) for (t,) in con.execute("SELECT title FROM entity")]
        finally:
            con.close()
        return {t: (n, ready) for t, n, ready in rows}

    def summary(self):
        s = self.state()
        files = len(list(self.notes.rglob("*.md")))
        con = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True, timeout=10)
        try:
            writes = dict(con.execute("SELECT file_write_status, COUNT(*) FROM note_content GROUP BY 1"))
        finally:
            con.close()
        con = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True, timeout=10)
        try:
            marked = con.execute("SELECT COUNT(*) FROM entity WHERE vector_sync_deferred_at IS NOT NULL").fetchone()[0]
        finally:
            con.close()
        return {"files": files, "notes": len(s), "write_status": writes, "marked_deferred": marked, "no_vector": sum(1 for _, r in s.values() if not r),
                "partial": sum(1 for n, r in s.values() if 0 < r < n),
                "missing": sorted(t for t, (n, r) in s.items() if not r or r < n)}

    def log_text(self):
        files = list(self.root.rglob("*.log")) + list(self.root.glob("server*.stderr"))
        return "".join(f.read_text(errors="replace") for f in files)


class Server:
    """`basic-memory mcp` on stdio, one JSON-RPC message per line."""

    def __init__(self, store):
        store.servers += 1
        err = open(store.root / f"server{store.servers}.stderr", "wb")
        self.p = subprocess.Popen(store.command(str(ARGS.install / "bin/basic-memory"), "mcp"), env=store.env,
                                  cwd=store.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                  start_new_session=True)
        err.close()
        self.answers, self.n, self.changed, self.eof = {}, 0, threading.Condition(), False
        threading.Thread(target=self._read, daemon=True).start()
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "check", "version": "0"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self):
        for line in self.p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            with self.changed:
                if isinstance(m, dict) and "method" not in m:
                    self.answers[m.get("id")] = m
                    self.arrived = time.monotonic()
                    self.changed.notify_all()
        with self.changed:
            self.eof = True
            self.changed.notify_all()

    def _send(self, m):
        self.p.stdin.write((json.dumps(m) + "\n").encode())
        self.p.stdin.flush()

    def request(self, method, params, timeout=120):
        self.n += 1
        self._send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        with self.changed:
            if not self.changed.wait_for(lambda: self.n in self.answers or self.eof, timeout):
                raise RuntimeError(f"timeout: {method}")
            if self.n not in self.answers:
                raise RuntimeError(f"server closed its output, exit {self.p.poll()}")
            m = self.answers.pop(self.n)
        if "error" in m:
            raise RuntimeError(str(m["error"]))
        return m["result"]

    def tool(self, name, arguments):
        r = self.request("tools/call", {"name": name, "arguments": {"project": PROJECT, **arguments}})
        text = "\n".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        if r.get("isError"):
            raise RuntimeError(f"{name}: {text[:1000]}")
        return text

    def write(self, title, content, overwrite=False):
        text = self.tool("bm_write", {"title": title, "directory": FOLDER, "content": content,
                                      **({"overwrite": True} if overwrite else {})})
        if not re.match(r"(Created|Updated) .+\.md\n", text):
            raise RuntimeError(f"not written: {text[:500]}")

    def search(self, query, mode=None, k=3):
        args = {"query": query, "page_size": k, "output_format": "json"}
        if mode:
            args["search_type"] = mode
        return [r.get("title") for r in json.loads(self.tool("bm_search", args))["results"][:k]]

    def kill(self, sig=signal.SIGKILL):
        self.p.send_signal(sig)
        self.signalled = time.monotonic()
        return self.p.wait(120)

    def close(self):
        """What an MCP client does at the end of a session: close stdin and wait."""
        self.p.stdin.close()
        self.signalled = time.monotonic()
        try:
            return self.p.wait(120)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
            return "hung"


def probe(server, titles=None):
    """Per note: found in the top 3? default and vector-only search, own words and paraphrase."""
    out = {}
    for title, _, own, para in NOTES:
        if titles is None or title in titles:
            out[title] = {key: title in server.search(q, mode) for key, q, mode in
                          (("own", own, None), ("para", para, None), ("vown", own, "vector"),
                           ("vpara", para, "vector"))}
    return out


def wait_embedded(store, limit):
    """Wait until every note in the database has all its vectors; returns False at the limit."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        s = store.state()
        if s and all(n and n == r for n, r in s.values()):
            return True
        time.sleep(0.5)
    return False


def record(row):
    with open(ARGS.out / "results.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps({k: v for k, v in row.items() if k != "probe"}), flush=True)


def text_for(i, short):
    return NOTES[i][1].split(". ")[0] + "." if short else NOTES[i][1]


def write_scenario(store, scenario):
    """Start a server and write; returns (server, moment of the last answer)."""
    server = Server(store)
    short = scenario.endswith("short")
    if scenario.startswith("burst"):  # ten notes one after another on a fresh server
        for i in range(10):
            server.write(NOTES[i][0], text_for(i, short))
    elif scenario == "one-cold":  # a session that saves one note
        server.write(NOTES[0][0], text_for(0, short))
    elif scenario == "one-warm":  # a session that has been running: model loaded, then one more note
        for i in range(1, 4):
            server.write(NOTES[i][0], text_for(i, short))
        if not wait_embedded(store, 60):
            raise RuntimeError("warm-up notes not embedded")
        server.write(NOTES[0][0], text_for(0, short))
    return server, server.arrived


def after_restart(store, row, seconds=60):
    server = Server(store)
    time.sleep(seconds)
    row["restarted"] = store.summary()
    row["probe"] = probe(server, set(store.state()))
    row["status"] = store.status()
    row["restart_close"] = server.close()


def control():
    for rep in range(3):
        store = Store(f"control-{rep}")
        server, _ = write_scenario(store, "burst")
        row = {"series": "control", "rep": rep, "idle": store.status(120)}
        row["before_close"] = store.summary()
        row["close"] = server.close()
        after_restart(store, row, ARGS.wait)
        record(row)


def kill():
    for scenario in ARGS.scenarios.split(","):
        for delay in map(int, ARGS.delays.split(",")):
            for rep in range(ARGS.reps):
                store = Store(f"kill-{scenario}-{delay}-{rep}")
                server, answered = write_scenario(store, scenario)
                time.sleep(max(0, answered + delay / 1000 - time.monotonic()))
                row = {"series": "kill", "scenario": scenario, "delay_ms": delay, "rep": rep}
                row["exit"] = server.kill()
                row["signal_ms"] = round((server.signalled - answered) * 1000, 1)
                row["at_death"] = store.summary()
                after_restart(store, row, ARGS.wait)
                record(row)


def graceful():
    for scenario in ARGS.scenarios.split(","):
        for way in ARGS.ways.split(","):
            for rep in range(ARGS.reps):
                store = Store(f"graceful-{scenario}-{way}-{rep}")
                server, answered = write_scenario(store, scenario)
                started = time.monotonic()
                code = server.close() if way == "eof" else server.kill(signal.SIGTERM)
                row = {"series": "graceful", "scenario": scenario, "way": way, "rep": rep, "exit": code,
                       "signal_ms": round((server.signalled - answered) * 1000, 1),
                       "exit_s": round(time.monotonic() - started, 2), "at_death": store.summary()}
                after_restart(store, row, ARGS.wait)
                record(row)


def two():
    for mode in ARGS.modes.split(","):
        for rep in range(ARGS.reps):
            store = Store(f"two-{mode}-{rep}")
            a = Server(store)
            b = Server(store) if mode == "two-servers" else a
            for i in range(10):  # in turns: 10 notes each
                for who, server in (("A", a), ("B", b)):
                    server.write(f"{NOTES[i][0]} {who}", f"{NOTES[i][1]} Entry {who}.")
            settled = wait_embedded(store, ARGS.wait)
            row = {"series": "two", "mode": mode, "rep": rep, "settled": settled, "running": store.summary(),
                   "status": store.status(),
                   "unique_errors": store.log_text().count("UNIQUE constraint failed: search_vector_chunks")}
            row["close"] = [a.close()] + ([b.close()] if b is not a else [])
            after_restart(store, row, ARGS.wait)
            row.pop("probe")
            found = re.findall(r"UNIQUE constraint failed: [^\n\"'\]]+", store.log_text())
            row["error_kinds"] = sorted(set(found))
            record(row)


def pending_store(name):
    """A store where SIGKILL right after the answer left the only note without a vector and unmarked."""
    for attempt in range(6):
        store = Store(f"{name}-{attempt}")
        server, _ = write_scenario(store, "one-cold")
        server.kill()
        if store.summary()["missing"]:
            return store
    raise RuntimeError("no pending note after 6 kills")


def step(store, label, **more):
    s = store.summary()
    record({"series": "repair", "step": label, "pending": len(s["missing"]), "marked": s["marked_deferred"],
            "status": store.status(), **more})
    return s["missing"]


def repair_server():
    """Restarts, another write, touch, edit, overwrite: each only while the note is still pending."""
    store = pending_store("steps")
    title = NOTES[0][0]
    server = Server(store)
    time.sleep(20)
    step(store, "1st restart, 20 s")
    for n in (2, 3):
        server.close()
        server = Server(store)
        time.sleep(20)
        step(store, f"restart {n}, 20 s")
    server.write("Unrelated note", "The compost bin needs turning on Sunday.")
    time.sleep(15)
    step(store, "another note written")
    path = store.notes / FOLDER / f"{title}.md"
    os.utime(path)
    time.sleep(15)
    step(store, "file touched (mtime only)")
    with open(path, "a") as f:
        f.write("\nOne more line added by hand.\n")
    time.sleep(20)
    step(store, "file edited while a server runs")
    server.close()
    store = pending_store("offline")
    with open(store.notes / FOLDER / f"{title}.md", "a") as f:
        f.write("\nEdited while no server ran.\n")
    server = Server(store)
    time.sleep(20)
    step(store, "file edited while no server ran, then a start")
    server.close()
    store = pending_store("overwrite")
    server = Server(store)
    server.write(title, NOTES[0][1], overwrite=True)
    time.sleep(15)
    step(store, "bm_write overwrite=true, same text")
    server.close()


def repair_wait():
    store = pending_store("wait")
    server = Server(store)
    time.sleep(300)
    step(store, "5 minutes of a running server", probe=probe(server, {NOTES[0][0]}))
    server.close()


def repair_commands():
    for command in ARGS.commands.split(","):
        args = command.split()
        store = pending_store("cmd-" + command.replace(" ", "").replace("-", "_"))
        code, out = store.cli(*args)
        step(store, "basic-memory " + command, exit=code, tail=out.strip().splitlines()[-3:])


def repair_live():
    store = pending_store("live")
    server = Server(store)
    time.sleep(10)
    step(store, "before, server running", probe=probe(server, {NOTES[0][0]}))
    code, _ = store.cli("reindex", "--embeddings")
    step(store, "reindex --embeddings while a server runs", exit=code, probe=probe(server, {NOTES[0][0]}))
    server.close()


def main():
    global ARGS
    p = argparse.ArgumentParser()
    p.add_argument("series", choices=["control", "kill", "graceful", "two", "repair_server", "repair_wait",
                                      "repair_commands", "repair_live"])
    p.add_argument("--install", type=Path, required=True)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--reps", type=int, default=5)
    p.add_argument("--wait", type=int, default=60)
    p.add_argument("--delays", default="0,20,50,100,300,1000")
    p.add_argument("--scenarios", default="burst")
    p.add_argument("--ways", default="eof,sigterm")
    p.add_argument("--modes", default="two-servers,one-server")
    p.add_argument("--commands", default="reindex --embeddings")
    ARGS = p.parse_args()
    ARGS.install, ARGS.cache = ARGS.install.expanduser().resolve(), ARGS.cache.expanduser().resolve()
    ARGS.out.mkdir(parents=True, exist_ok=True)
    globals()[ARGS.series]()


if __name__ == "__main__":
    main()
