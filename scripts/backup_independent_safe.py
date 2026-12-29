#!/usr/bin/env python3
"""Second part of the independent repeat (see backup_independent.py): the four safe ways for four systems, and the
Graphiti slow copy. Own writers and copy commands. Server starting code follows memlab/ (allowed: starting code only).

  backup_independent_safe.py fill SYSTEM --facts N
  backup_independent_safe.py safe SYSTEM --ways stopped,clone,quiet,documented --trials 3
  backup_independent_safe.py slow --checkpoint default|5s --pace 0 --mode a --trials 3 --mbps M
"""
import argparse
import ctypes
import http.client
import json
import os
import random
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backup_independent import (ROOT, SHARED, WORK, answered, clean, clone, env_for,
                                events, fact, file_list, mem0_call, mem0_env, prune, record, saves)

HERE = Path(__file__).resolve()
TOKEN = re.compile(r" is ([a-z]{10})\.")
PY = sys.executable


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def paced(log, tag, pace, count, stop, pause, save):
    """One writer for all systems: save, log begin and end; idle (still open) while `pause` exists."""
    first = None
    with open(log, "a") as f:
        def note(row):
            f.write(json.dumps(row) + "\n")
            f.flush()
        for n in range(count):
            if first is not None and pace:
                due = first + n * pace
                while time.monotonic() < due - 0.05 and not stop.exists():
                    time.sleep(0.02)
                while time.monotonic() < due and not stop.exists():
                    pass
            while pause.exists() and not stop.exists():
                time.sleep(0.05)
            if stop.exists():
                return
            token, text = fact(tag, n)
            t = time.monotonic()
            first = t if first is None else first
            note({"ev": "begin", "n": n, "token": token, "t": t})
            try:
                ok, ident = True, save(token, text)
            except Exception as e:
                ok, ident = False, repr(e)[:300]
            note({"ev": "end", "n": n, "ok": ok, "id": ident, "t": time.monotonic()})
        while not stop.exists() and pace >= 0 and pause.exists():
            time.sleep(0.05)


def say(out, row):
    out.write(json.dumps(row) + "\n")
    out.flush()


def run_host(argv, env, cwd, timeout=900):
    p = subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    lines = p.stdout.strip().splitlines()
    try:
        answer = json.loads(lines[-1])
    except (ValueError, IndexError):
        answer = {"opened": False, "error": f"exit {p.returncode}: {p.stderr[-1200:]}"}
    answer["stderr"] = p.stderr[-800:]
    return answer


def stop_group(p, timeout=90):
    if p.poll() is None:
        os.killpg(p.pid, signal.SIGTERM)
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait(30)
            return "killed"
    return p.returncode


# ------------------------------------------------------------------ systems

class Mem0:
    name = "mem0"

    def start(self, R):
        return None

    def stop(self, server):
        return None

    def writer(self, R, server, log, tag, pace, count, stop, pause):
        argv = [str(SHARED / "systems/mem0/bin/python"), "-I", "-B", str(HERE), "host-mem0", str(R), str(log), tag,
                str(pace), str(count), str(stop), str(pause)]
        return subprocess.Popen(argv, env=mem0_env(R), cwd=R, stdout=subprocess.PIPE, stderr=open(R / "writer.err", "a"))

    def check(self, R, server, action, tag):
        r = mem0_call(R, "list" if action == "list" else "open-save", *([] if action == "list" else [tag]))
        if not r.get("opened"):
            return {"opened": False, "error": r.get("error"), "stderr": r.get("stderr", "")[-500:]}
        listed = set(TOKEN.findall("\n".join(r["memories"])))
        direct = set()
        db = R / "data/qdrant/collection/mem0/storage.sqlite"
        if db.exists():
            con = sqlite3.connect(db)
            for (blob,) in con.execute("SELECT point FROM points"):
                direct.update(t.decode() for t in re.findall(rb" is ([a-z]{10})\.", blob))
            con.close()
        save = r.get("save")
        return {"opened": True, "listed": listed, "direct": direct, "save": save, "stderr": r.get("stderr", "")[-500:]}

    def documented_backup(self, R, server, dest):
        (dest / "qdrant/collection/mem0").mkdir(parents=True)
        out = []
        for rel in ("qdrant/collection/mem0/storage.sqlite", "history.db"):
            out.append(shell(["/usr/bin/sqlite3", "-cmd", ".timeout 20000", str(R / "data" / rel),
                              f".backup '{dest / rel}'"]))
        out.append(shell(["/bin/cp", str(R / "data/qdrant/meta.json"), str(dest / "qdrant/meta.json")]))
        out.append(shell(["/bin/cp", "-R", str(R / "data/mem0"), str(dest / "mem0")]))
        return out

    def documented_restore(self, R, dest):
        return [shell(["/bin/cp", "-R", str(dest), str(R / "data")])]


class BasicMemory:
    name = "basic-memory"
    install = SHARED / "systems/basic-memory"

    def env(self, R):
        return env_for(R, {"BASIC_MEMORY_CONFIG_DIR": str(R / "data/config"), "BASIC_MEMORY_HOME": str(R / "data/notes"),
                           "BASIC_MEMORY_NO_PROMOS": "1", "BASIC_MEMORY_AUTO_UPDATE": "false",
                           "FASTEMBED_CACHE_PATH": str(R / "home/fastembed"), "HF_HUB_OFFLINE": "1"})

    def start(self, R):
        (R / "data/config").mkdir(parents=True, exist_ok=True)
        (R / "data/notes").mkdir(parents=True, exist_ok=True)
        (R / "home").mkdir(exist_ok=True)
        if not (R / "home/fastembed").exists():
            clone(SHARED / "cache/fastembed", R / "home/fastembed")
        return None

    def stop(self, server):
        return None

    def argv(self, R, *args):
        return [PY, "-B", str(HERE), "host-bm", str(R), *map(str, args)]

    def writer(self, R, server, log, tag, pace, count, stop, pause):
        return subprocess.Popen(self.argv(R, "write", log, tag, pace, count, stop, pause), env=self.env(R), cwd=R,
                                stdout=subprocess.PIPE, stderr=open(R / "writer.err", "a"))

    def check(self, R, server, action, tag):
        r = run_host(self.argv(R, action, tag), self.env(R), R)
        if not r.get("opened"):
            return r
        listed = set(r["listed"])
        direct, rows = set(), set()
        for note in (R / "data/notes").rglob("*.md"):
            direct.update(TOKEN.findall(note.read_text(errors="replace")))
        db = R / "data/config/memory.db"
        con = sqlite3.connect(db)
        for (path,) in con.execute("SELECT file_path FROM entity"):
            rows.update(re.findall(r"fact ([a-z]{10})\.md", path))
        r["integrity"] = [x[0] for x in con.execute("PRAGMA quick_check(3)")] if action == "list" else None
        con.close()
        return {**r, "listed": listed, "direct": direct & rows}

    def documented_backup(self, R, server, dest):
        (dest / "config").mkdir(parents=True)
        return [shell(["/usr/bin/sqlite3", "-cmd", ".timeout 20000", str(R / "data/config/memory.db"),
                       f".backup '{dest / 'config/memory.db'}'"]),
                shell(["/bin/cp", str(R / "data/config/config.json"), str(dest / "config/config.json")]),
                shell(["/usr/bin/rsync", "-a", f"{R / 'data/notes'}/", f"{dest / 'notes'}/"])]

    def documented_restore(self, R, dest):
        return [shell(["/bin/cp", "-R", str(dest), str(R / "data")])]


class Hindsight:
    name = "hindsight"
    install = SHARED / "systems/hindsight"

    def env(self, R):
        cfg = json.loads((R / "server.json").read_text())
        return env_for(R, {
            "HINDSIGHT_API_DATABASE_URL": (f"pg0://hindsight:{cfg['pg']}?data_dir={quote(str(R / 'data/pg'))}"
                                           "&listen_addresses=127.0.0.1&unix_socket_directories=%20"),
            "HINDSIGHT_API_HOST": "127.0.0.1", "HINDSIGHT_API_PORT": str(cfg["api"]),
            "HINDSIGHT_API_LLM_PROVIDER": "none", "HINDSIGHT_API_RERANKER_PROVIDER": "rrf",
            "HF_HOME": str(SHARED / "cache/hf"), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1", "LITELLM_LOCAL_MODEL_COST_MAP": "True",
            "FASTMCP_CHECK_FOR_UPDATES": "off"})

    def start(self, R):
        if not (R / "server.json").exists():
            (R / "server.json").write_text(json.dumps({"pg": free_port(), "api": free_port()}))
        (R / ".env").touch()
        env = self.env(R)
        log = open(R / "server.err", "a")
        p = subprocess.Popen([str(self.install / "bin/python"), "-I", "-B", str(ROOT / "memlab/hosts/hindsight_host.py"),
                              str(R)], env=env, cwd=R, stdin=subprocess.PIPE, stdout=log, stderr=log,
                             start_new_session=True)
        p.run_dir = R
        api = int(env["HINDSIGHT_API_PORT"])
        for _ in range(900):
            if p.poll() is not None:
                break
            try:
                http_json(api, "GET", "/health", timeout=5)
                return p
            except Exception:
                time.sleep(0.2)
        self.stop(p)
        raise RuntimeError("hindsight did not start: " + (R / "server.err").read_text()[-1500:])

    def stop(self, p):
        code = stop_group(p)
        pidfile = p.run_dir / "data/pg/postmaster.pid"
        for _ in range(200):
            if not pidfile.exists():
                return code
            time.sleep(0.1)
        return "postgres still running"

    def argv(self, R, *args):
        api = json.loads((R / "server.json").read_text())["api"]
        return [PY, "-B", str(HERE), "host-hs", str(api), *map(str, args)]

    def writer(self, R, server, log, tag, pace, count, stop, pause):
        return subprocess.Popen(self.argv(R, "write", log, tag, pace, count, stop, pause), env=env_for(R), cwd=R,
                                stdout=subprocess.PIPE, stderr=open(R / "writer.err", "a"))

    def pg(self, R, sql):
        cfg = json.loads((R / "server.json").read_text())
        info = json.loads((R / "home/.pg0/instances/hindsight/instance.json").read_text())
        psql = next((R / "home/.pg0/installation").glob("*/bin/psql"))
        out = subprocess.run([str(psql), "-h", "127.0.0.1", "-p", str(cfg["pg"]), "-U", "hindsight", "-d", "hindsight",
                              "-At", "-c", sql], env={**env_for(R), "PGPASSWORD": info["password"]},
                             capture_output=True, text=True, timeout=60)
        if out.returncode:
            raise RuntimeError(out.stderr[-500:])
        return out.stdout

    def check(self, R, server, action, tag):
        r = run_host(self.argv(R, action, tag), env_for(R), R)
        if not r.get("opened"):
            return r
        direct = set(TOKEN.findall(self.pg(R, "SELECT text FROM memory_units")))
        return {**r, "listed": set(r["listed"]), "direct": direct}

    def admin(self, R, *args):
        return shell([str(self.install / "bin/hindsight-admin"), *args], env=self.env(R), cwd=R)

    def documented_backup(self, R, server, dest):
        dest.mkdir(parents=True)
        return [self.admin(R, "backup", str(dest / "backup.zip"))]

    def documented_restore(self, R, dest):
        shutil.rmtree(R / "home/.pg0/instances", ignore_errors=True)
        (R / "data").mkdir()
        # the schema first: restore only copies rows into tables that exist
        return [self.admin(R, "run-db-migration"), self.admin(R, "restore", str(dest / "backup.zip"), "--yes")]


class Neo4jServer:
    install = SHARED / "systems/graphiti"

    def __init__(self, extra=()):
        self.extra = list(extra)

    def neo_env(self, R):
        return {"PATH": "/usr/bin:/bin", "HOME": str(R / "home"), "NEO4J_CONF": str(R / "neo4j/conf"),
                "JAVA_HOME": str(self.install / "jre/Contents/Home")}

    def configure(self, R, port):
        nd = R / "neo4j"
        shutil.rmtree(nd, ignore_errors=True)
        for sub in ("conf", "tmp", "logs", "run", "import", "plugins", "licenses"):
            (nd / sub).mkdir(parents=True)
        (R / "data/neo4j").mkdir(parents=True, exist_ok=True)
        (R / "home").mkdir(exist_ok=True)
        for f in ("user-logs.xml", "server-logs.xml"):
            shutil.copy(self.install / "neo4j/conf" / f, nd / "conf" / f)
        conf = [line for line in (self.install / "neo4j/conf/neo4j.conf").read_text().splitlines()
                if line.startswith("server.jvm.additional")]
        conf += ["server.default_listen_address=127.0.0.1", f"server.bolt.listen_address=127.0.0.1:{port}",
                 "server.http.enabled=false", "server.https.enabled=false", "dbms.security.auth_enabled=false",
                 "dbms.usage_report.enabled=false", "server.memory.heap.initial_size=512m",
                 "server.memory.heap.max_size=512m", "server.memory.pagecache.size=128m",
                 f"server.jvm.additional=-Djava.io.tmpdir={nd}/tmp", f"server.directories.data={R}/data/neo4j"]
        for key in ("logs", "run", "import", "plugins", "licenses"):
            conf.append(f"server.directories.{key}={nd}/{key}")
        (nd / "conf/neo4j.conf").write_text("\n".join(conf + self.extra) + "\n")


class Graphiti(Neo4jServer):
    name = "graphiti"

    def start(self, R):
        port = free_port()
        self.configure(R, port)
        (R / "bolt").write_text(str(port))
        log = R / "neo4j/console.log"
        p = subprocess.Popen([str(self.install / "neo4j/bin/neo4j"), "console"], env=self.neo_env(R), cwd=R,
                             stdin=subprocess.DEVNULL, stdout=open(log, "w"), stderr=subprocess.STDOUT,
                             start_new_session=True)
        for _ in range(360):
            if "Started." in log.read_text(errors="replace"):
                return p
            if p.poll() is not None:
                break
            time.sleep(0.5)
        stop_group(p)
        raise RuntimeError("neo4j did not start: " + log.read_text(errors="replace")[-1500:])

    def stop(self, p):
        return stop_group(p)

    def argv(self, R, *args):
        port = (R / "bolt").read_text()
        return [str(self.install / "venv/bin/python"), "-I", "-B", str(HERE), "host-graphiti", port, *map(str, args)]

    def env(self, R):
        return env_for(R, {"GRAPHITI_TELEMETRY_ENABLED": "false"})

    def writer(self, R, server, log, tag, pace, count, stop, pause):
        return subprocess.Popen(self.argv(R, "write", log, tag, pace, count, stop, pause), env=self.env(R), cwd=R,
                                stdout=subprocess.PIPE, stderr=open(R / "writer.err", "a"))

    def check(self, R, server, action, tag):
        r = run_host(self.argv(R, action, tag), self.env(R), R)
        if not r.get("opened"):
            return r
        return {**r, "listed": set(r["listed"]), "direct": set(r["direct"])}

    def raw(self, R, action, *args):
        return run_host(self.argv(R, action, *args), self.env(R), R)

    def documented_backup(self, R, server, dest):
        """Community edition: dump is offline only, so the server is stopped first."""
        stopped = self.stop(server)
        dest.mkdir(parents=True)
        out = [{"cmd": "stop neo4j (SIGTERM)", "rc": stopped if isinstance(stopped, int) else -1, "stderr": ""}]
        for db in ("neo4j", "system"):
            out.append(shell([str(self.install / "neo4j/bin/neo4j-admin"), "database", "dump", db,
                              f"--to-path={dest}"], env=self.neo_env(R), cwd=R))
        return out

    def documented_restore(self, R, dest):
        self.configure(R, int((R / "bolt").read_text()))
        return [shell([str(self.install / "neo4j/bin/neo4j-admin"), "database", "load", db, f"--from-path={dest}",
                       "--overwrite-destination=true"], env=self.neo_env(R), cwd=R) for db in ("system", "neo4j")]


SYSTEMS = {"mem0": Mem0, "basic-memory": BasicMemory, "hindsight": Hindsight, "graphiti": Graphiti}


def shell(argv, env=None, cwd=None):
    t = time.monotonic()
    p = subprocess.run(argv, capture_output=True, text=True, timeout=900, env=env, cwd=cwd)
    return {"cmd": " ".join(argv), "rc": p.returncode, "s": round(time.monotonic() - t, 3),
            "stderr": p.stderr[-900:] + ("" if p.returncode == 0 else p.stdout[-500:])}


def clonefile(src, dst):
    lib = ctypes.CDLL(None, use_errno=True)
    t = time.monotonic()
    rc = lib.clonefile(os.fsencode(src), os.fsencode(dst), 0)
    return {"cmd": f"clonefile({src}, {dst}, 0)", "rc": rc, "s": round(time.monotonic() - t, 3),
            "stderr": os.strerror(ctypes.get_errno()) if rc else ""}


# ------------------------------------------------------------------ servers for model and hosts

def fake_model_server():
    """Graphiti's scripted model and embedder on 127.0.0.1: the harness's fake endpoint, started here."""
    sys.path.insert(0, str(ROOT))
    from memlab.hosts import fake_model

    server = fake_model.serve(0, "/dev/null")
    return f"http://127.0.0.1:{server.server_address[1]}/v1"


def build_dir(system):
    return WORK / f"safe-{system}"


def fill(system, count, model_url):
    """A filled, stopped store kept as R.template; every trial is a clone of it at the same path R."""
    sysm, R = SYSTEMS[system](), build_dir(system)
    template = Path(f"{R}.template")
    if template.exists():
        return
    shutil.rmtree(R, ignore_errors=True)
    R.mkdir(parents=True)
    t = time.monotonic()
    if system == "graphiti":
        (R / "model_url").write_text(model_url)
    server = sysm.start(R)
    try:
        if system == "hindsight":
            port = json.loads((R / "server.json").read_text())["api"]
            http_json(port, "PUT", "/v1/default/banks/memlab", {})
        w = sysm.writer(R, server, R / "acks.jsonl", "fill", 0, count, R / "stop", R / "pause")
        w.wait(3600)
    finally:
        sysm.stop(server)
    n = len(answered(R / "acks.jsonl"))
    print(f"filled {system}: {n} of {count} in {time.monotonic() - t:.0f} s", flush=True)
    if n != count:
        raise SystemExit("fill failed: " + str([e for e in events(R / "acks.jsonl") if e.get("ok") is False][:3])
                         + (R / "writer.err").read_text()[-1500:])
    os.rename(R, template)


def fresh(system):
    R = build_dir(system)
    shutil.rmtree(R, ignore_errors=True)
    clone(Path(f"{R}.template"), R)
    (R / "stop").unlink(missing_ok=True)
    return R


def wait_saves(log, writer, base, n, timeout=300):
    deadline = time.monotonic() + timeout
    while len(answered(log)) < base + n:
        if writer.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("writer did not save")
        time.sleep(0.02)


def restore_and_check(sysm, R, counted, t, restore):
    """Original first (must hold all), then the copy at the original path."""
    server = sysm.start(R)
    try:
        original = sysm.check(R, server, "list", "x")
    finally:
        sysm.stop(server)
    t["original_holds_all"] = bool(original.get("opened")) and counted <= original["listed"] & original["direct"]
    os.rename(R / "data", R / "orig")
    t["restore"] = restore()
    mark = (R / "server.err").stat().st_size if (R / "server.err").exists() else 0
    try:
        server = sysm.start(R)
    except RuntimeError as e:
        t.update(opened=False, open_error=str(e)[-1200:], verdict="refused", counted_listed=0, counted_direct=0)
        return
    try:
        if hasattr(sysm, "raw"):  # what the database itself says, before anything is written
            (R / "counted.json").write_text(json.dumps(sorted(counted)))
            t["raw"] = sysm.raw(R, "raw")
        r = sysm.check(R, server, "open-save", "new" + str(t["trial"]) + t["way"])
    finally:
        sysm.stop(server)
    t["opened"] = bool(r.get("opened"))
    said = r.get("stderr", "")
    for name in ("neo4j/console.log", "neo4j/logs/debug.log"):  # read before the next start removes them
        if (R / name).exists():
            said += (R / name).read_text(errors="replace")
    if (R / "server.err").exists():
        said += (R / "server.err").read_text(errors="replace")[mark:]
    t["open_says"] = [line[:250] for line in said.splitlines()
                      if re.search(r"error|corrupt|recover|warn|fail|malformed", line, re.I)][:6]
    if not t["opened"]:
        online = t.get("raw", {}).get("status", {}).get("neo4j") == "online"
        t.update(open_error=r.get("error"), verdict="unreadable" if online else "refused", counted_listed=0,
                 counted_direct=0)
        return
    t["counted_listed"], t["counted_direct"] = len(counted & r["listed"]), len(counted & r["direct"])
    t["new_save"] = r["save"]["ok"]
    if not t["new_save"]:
        t["new_save_error"] = r["save"].get("error")
    server = sysm.start(R)
    try:
        again = sysm.check(R, server, "list", "x")
    finally:
        sysm.stop(server)
    t["new_save_listed_after_restart"] = bool(again.get("opened")) and r["save"]["token"] in again["listed"]
    whole = t["counted_listed"] == t["counted_direct"] == len(counted)
    t["verdict"] = "whole" if whole else "empty" if not t["counted_listed"] else "partial"


def safe_trial(system, way, index):
    sysm, R = SYSTEMS[system](), fresh(system)
    log, stop, pause, copy = R / "acks.jsonl", R / "stop", R / "pause", R / "copy"
    base = len(answered(log))
    rng = random.Random(f"{system}{way}{index}")
    t = {"system": system, "batch": "safe3", "way": way, "trial": index, "phases_s": {}}
    mark = time.monotonic()

    def phase(name):
        nonlocal mark
        t["phases_s"][name] = round(time.monotonic() - mark, 2)
        mark = time.monotonic()

    server = sysm.start(R)
    writer = sysm.writer(R, server, log, f"{way}{index}", 0, 100000, stop, pause)
    server_up = True
    try:
        wait_saves(log, writer, base, rng.randint(10, 40))
        time.sleep(rng.uniform(0, 0.3))
        phase("writing")
        if way == "stopped":
            stop.write_text("")
            writer.wait(120)
            sysm.stop(server)
            server_up = False
        elif way == "quiet":
            pause.write_text("")
            while True:  # ten seconds after the last answer
                done = [e["t"] for e in events(log) if e["ev"] == "end"]
                began = sum(e["ev"] == "begin" for e in events(log))
                if began == len(done) and time.monotonic() - done[-1] >= 10:
                    break
                time.sleep(0.2)
        started = time.monotonic()
        if way == "control-old":  # the check must see a loss: the store as it was before this trial's saves
            copied = [shell(["/bin/cp", "-c", "-R", f"{build_dir(system)}.template/data", str(copy)])]
        elif way in ("stopped", "quiet"):
            copied = [shell(["/usr/bin/rsync", "-a", f"{R / 'data'}/", f"{copy}/"])]
        elif way == "clone":
            copied = [clonefile(R / "data", copy)]
        else:
            copied = sysm.documented_backup(R, server, copy)
            if system == "graphiti":
                server_up = False
        ended = time.monotonic()
        phase("copy")
        rows = events(log)
        mine = saves(rows)[base:]
        t["copy"] = copied
        t["copy_s"] = round(ended - started, 3)
        t["copy_files"] = file_list(copy)
        t["in_flight_at_start"] = any(x[1] <= started <= (x[2] or 1e18) for x in mine)
        t["saves_overlapping"] = sum(x[1] <= ended and (x[2] or 1e18) >= started for x in mine)
        last = max((e["t"] for e in rows if e["ev"] == "end" and e["t"] < started), default=None)
        t["since_last_answer_s"] = None if last is None else round(started - last, 3)
        counted = {x[0] for x in answered(log, before=started)}
        t["counted"] = len(counted)
    finally:
        stop.write_text("")
        try:
            writer.wait(180)
        except subprocess.TimeoutExpired:
            writer.kill()
        if server_up:
            sysm.stop(server)
    pause.unlink(missing_ok=True)
    phase("stop")
    if way == "documented":
        restore_and_check(sysm, R, counted, t, lambda: sysm.documented_restore(R, copy))
    else:
        restore_and_check(sysm, R, counted, t, lambda: [shell(["/bin/cp", "-c", "-R", str(copy), str(R / "data")])])
    phase("check")
    finish(t, R)


def finish(t, R):
    text = json.dumps(t).replace(str(R), "$T").replace(str(SHARED), "$LAB")
    record(json.loads(text))
    print(clean(json.dumps({k: t.get(k) for k in ("system", "way", "checkpoint", "pace", "mode", "trial", "verdict",
                                                  "counted", "counted_listed", "counted_direct", "copy_s",
                                                  "original_holds_all", "new_save", "phases_s")})), flush=True)
    if t.get("way") == "control-old" and t.get("verdict") == "partial" and t.get("original_holds_all"):
        shutil.rmtree(R, ignore_errors=True)
        return
    # safe ways and Neo4j's own checkpoint settings are expected whole; a short interval may lose
    short = t.get("checkpoint", "default") != "default" and t.get("way") == "live"
    prune(R, t, None if short else {"whole"})


# ------------------------------------------------------------------ Graphiti: slow copy

def slow_trial(checkpoint, pace, mode, index, kbps, way="live"):
    """`rsync -a --bwlimit` of the Neo4j data folder while the writer saves (way quiet: after 10 s without saves)."""
    # aimN: interval N s, and the copy starts 8 s before the next checkpoint is due (Community has no db.checkpoint())
    aim = float(checkpoint[3:]) if checkpoint.startswith("aim") else None
    if aim:
        checkpoint_time = f"{int(aim)}s"
    extra = [] if checkpoint == "default" else [f"db.checkpoint.interval.time={checkpoint_time if aim else checkpoint}"]
    sysm, R = Graphiti(extra), fresh("graphiti")
    (R / "model_url").write_text(MODEL_URL)
    log, stop, pause, copy = R / "acks.jsonl", R / "stop", R / "pause", R / "copy"
    base = len(answered(log))
    rng = random.Random(f"slow{checkpoint}{pace}{mode}{index}{way}")
    t = {"system": "graphiti", "batch": "slow2", "way": way, "checkpoint": checkpoint, "pace": pace, "mode": mode,
         "trial": index, "bwlimit_kbps": kbps}
    server = sysm.start(R)
    writer = sysm.writer(R, server, log, f"s{checkpoint}{pace}{mode}{index}{way}", pace, 100000, stop, pause)
    try:
        wait_saves(log, writer, base, 1)
        first = [e for e in events(log) if e["ev"] == "begin"][base]["t"]
        if way == "quiet":
            wait_saves(log, writer, base, 30)
            pause.write_text("")
            time.sleep(10.5)
        elif not pace:
            wait_saves(log, writer, base, rng.randint(20, 40))
        elif mode == "a":
            time.sleep(max(0.0, first + pace + rng.uniform(0, pace) - time.monotonic()))
        else:
            due = first + pace
            lead = rng.uniform(0, 0.05)
            while time.monotonic() < due - lead:
                time.sleep(0.005)
        argv = ["/usr/bin/rsync", "-a", f"--bwlimit={kbps}", f"{R / 'data'}/", f"{copy}/"]
        console = R / "neo4j/console.log"
        debug = R / "neo4j/logs/debug.log"
        before = debug.stat().st_size if debug.exists() else 0
        def checkpoints():
            """Wall-clock times at which Neo4j's own log says a checkpoint of the database neo4j completed."""
            text = debug.read_text(errors="replace") if debug.exists() else ""
            return [datetime.strptime(x[:28], "%Y-%m-%d %H:%M:%S.%f%z").timestamp() for x in text.splitlines()
                    if "[neo4j/" in x and "checkpoint completed" in x]

        if aim:
            # a restarted database does not checkpoint at start: the interval then counts from the start
            started_line = next(x for x in console.read_text().splitlines() if x.rstrip().endswith("Started."))
            since = checkpoints() or [datetime.strptime(started_line[:28], "%Y-%m-%d %H:%M:%S.%f%z").timestamp()]
            target = since[-1] + aim - 8
            if target < time.time():
                raise RuntimeError("the moment to aim at has passed")
            time.sleep(target - time.time())
        wall = time.time()
        started = time.monotonic()
        done = subprocess.run(argv, capture_output=True, text=True, timeout=600)
        ended = time.monotonic()
        t["checkpoint_at_s"] = [round(x - wall, 1) for x in checkpoints() if 0 <= x - wall <= ended - started]
        said = debug.read_text(errors="replace")[before:] if debug.exists() else ""
        t["checkpoints_completed_during_copy"] = len(re.findall(r"checkpoint completed", said, re.I))
        t["copy_files"] = file_list(copy)
        t["checkpoint_lines"] = [x[-220:] for x in said.splitlines() if "checkpoint" in x.lower()][:4]
        rows = events(log)
        mine = saves(rows)[base:]
        t.update(command=" ".join(argv), exit=done.returncode, stderr=done.stderr[-700:],
                 copy_s=round(ended - started, 2),
                 in_flight_at_start=any(x[1] <= started <= (x[2] or 1e18) for x in mine),
                 saves_overlapping=sum(x[1] <= ended and (x[2] or 1e18) >= started for x in mine))
        last = max((e["t"] for e in rows if e["ev"] == "end" and e["t"] < started), default=None)
        t["since_last_answer_s"] = None if last is None else round(started - last, 3)
        order = [x[0] for x in answered(log, before=started)]
        counted = set(order)
        t["counted"] = len(counted)
        t["console"] = console.read_text(errors="replace").count("ERROR")
    finally:
        stop.write_text("")
        try:
            writer.wait(180)
        except subprocess.TimeoutExpired:
            writer.kill()
        sysm.stop(server)
    pause.unlink(missing_ok=True)
    holder = {}

    def restore():
        return [shell(["/bin/cp", "-c", "-R", str(copy), str(R / "data")])]

    original_check = sysm.check

    def spy(R_, server_, action, tag):
        r = original_check(R_, server_, action, tag)
        if action == "open-save" and r.get("opened"):
            holder["r"] = r
        return r

    sysm.check = spy
    restore_and_check(sysm, R, counted, t, restore)
    if "r" in holder:
        # how many of the newest counted facts are gone, and is the loss only at the end
        missing = [i for i, token in enumerate(order) if token not in holder["r"]["listed"] & holder["r"]["direct"]]
        t["lost"] = len(missing)
        t["lost_are_the_newest"] = missing == list(range(len(order) - len(missing), len(order)))
    finish(t, R)


# ------------------------------------------------------------------ hosts

def host_mem0(args):
    R, log, tag, pace, count, stop, pause = args
    os.dup2(2, 1)
    from mem0 import Memory

    m = Memory.from_config({
        "vector_store": {"provider": "qdrant", "config": {"path": f"{R}/data/qdrant", "embedding_model_dims": 384}},
        "embedder": {"provider": "fastembed", "config": {"model": "BAAI/bge-small-en-v1.5", "embedding_dims": 384}},
        "history_db_path": f"{R}/data/history.db"})

    def save(token, text):
        r = m.add(text, user_id="u", infer=False)["results"]
        assert len(r) == 1 and r[0]["event"] == "ADD", r
        return r[0]["id"]

    paced(log, tag, float(pace), int(count), Path(stop), Path(pause), save)
    m.close()


class Mcp:
    def __init__(self, R):
        real = __import__("pwd").getpwuid(os.getuid()).pw_dir
        deny = f'(subpath "{real}/.basic-memory") (subpath "{real}/basic-memory")'
        self.p = subprocess.Popen(
            ["/usr/bin/sandbox-exec", "-p", f"(version 1)(allow default)(deny file* {deny})",
             str(BasicMemory.install / "bin/basic-memory"), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=open(Path(R) / "server.err", "a"), text=True, cwd=R)
        self.n = 0
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "independent", "version": "0"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message):
        self.p.stdin.write(json.dumps(message) + "\n")
        self.p.stdin.flush()

    def request(self, method, params):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("basic-memory closed its output")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("id") == self.n and "method" not in message:
                if "error" in message:
                    raise RuntimeError(str(message["error"]))
                return message["result"]

    def tool(self, name, arguments):
        r = self.request("tools/call", {"name": name, "arguments": {"project": "main", **arguments}})
        text = "\n".join(c.get("text", "") for c in r.get("content", []))
        if r.get("isError"):
            raise RuntimeError(text[:600])
        return text

    def close(self):
        self.p.stdin.close()
        self.p.wait(60)

    def save(self, token, text):
        answer = self.tool("bm_write", {"title": f"fact {token}", "directory": "facts", "content": text})
        if not answer.startswith("Created"):
            raise RuntimeError(answer[:300])
        return token

    def listing(self):
        found, page = set(), 1
        while True:
            a = json.loads(self.tool("bm_list", {"path": "facts", "page": page, "page_size": 100,
                                                 "output_format": "json"}))
            for node in a["nodes"]:
                found.update(re.findall(r"fact ([a-z]{10})\.md", node.get("file_path") or ""))
            if not a.get("has_more"):
                return sorted(found)
            page += 1


def host_bm(args):
    R, action, *rest = args
    real = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    try:
        m = Mcp(R)
    except Exception as e:
        return say(real, {"opened": False, "error": repr(e)[:600]})
    try:
        if action == "write":
            log, tag, pace, count, stop, pause = rest
            paced(log, tag, float(pace), int(count), Path(stop), Path(pause), m.save)
        elif action == "list":
            say(real, {"opened": True, "listed": m.listing()})
        else:
            listed = m.listing()
            token, text = fact(rest[0], 0)
            try:
                m.save(token, text)
                save = {"ok": True, "token": token}
            except Exception as e:
                save = {"ok": False, "token": token, "error": repr(e)[:400]}
            say(real, {"opened": True, "listed": listed, "save": save})
    except Exception as e:
        say(real, {"opened": False, "error": repr(e)[:600]})
    finally:
        m.close()


def http_json(port, method, path, body=None, timeout=60):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json"})
        r = c.getresponse()
        data = r.read()
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}: {data[:400]!r}")
        return json.loads(data)
    finally:
        c.close()


def host_hs(args):
    port, action, *rest = args
    real, base = sys.stdout, "/v1/default/banks/memlab"

    def save(token, text):
        a = http_json(int(port), "POST", base + "/memories",
                      {"items": [{"content": text, "document_id": f"fact-{token}"}], "async": False})
        if a.get("success") is not True or a.get("items_count") != 1:
            raise RuntimeError(str(a))
        return token

    def listing():
        found, offset = set(), 0
        while True:
            a = http_json(int(port), "GET", f"{base}/memories/list?limit=500&offset={offset}")
            for item in a["items"]:
                found.update(TOKEN.findall(item["text"]))
            offset += len(a["items"])
            if not a["items"] or offset >= a["total"]:
                return sorted(found)

    try:
        if action == "write":
            log, tag, pace, count, stop, pause = rest
            paced(log, tag, float(pace), int(count), Path(stop), Path(pause), save)
        elif action == "list":
            say(real, {"opened": True, "listed": listing()})
        else:
            listed = listing()
            token, text = fact(rest[0], 0)
            try:
                save(token, text)
                outcome = {"ok": True, "token": token}
            except Exception as e:
                outcome = {"ok": False, "token": token, "error": repr(e)[:400]}
            say(real, {"opened": True, "listed": listed, "save": outcome})
    except Exception as e:
        say(real, {"opened": False, "error": repr(e)[:600]})


def host_graphiti(args):
    """Runs in the Graphiti venv. MODEL url: the file model_url in the run folder (cwd)."""
    port, action, *rest = args
    real = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    import asyncio
    from datetime import datetime, timezone

    from graphiti_core import Graphiti as G
    from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient
    from graphiti_core.driver.neo4j_driver import Neo4jDriver
    from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
    from graphiti_core.llm_client import LLMConfig, LLMRuntime, LLMTransport
    from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
    from graphiti_core.nodes import EpisodeType

    url = Path("model_url").read_text()
    config = LLMConfig(api_key="sk-dummy", base_url=url, model="fake")
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    run = loop.run_until_complete

    async def make():
        g = G(graph_driver=Neo4jDriver(f"bolt://127.0.0.1:{port}", None, None),
              llm_runtime=LLMRuntime(model=LLMTransport(OpenAIGenericClient(config=config)).model("fake")),
              embedder=OpenAIEmbedder(config=OpenAIEmbedderConfig(api_key="sk-dummy", base_url=url,
                                                                  embedding_model="fake")),
              cross_encoder=OpenAIRerankerClient(config=config))
        await g.build_indices_and_constraints()
        return g

    async def add(g, text):
        r = await g.add_episode(name="note", episode_body=text, source=EpisodeType.text, source_description="note",
                                reference_time=datetime.now(timezone.utc), group_id="g")
        return r.episode.uuid

    async def listing(g):
        try:
            episodes = await g.nodes.episode.get_by_group_ids(["g"])
        except Exception as e:
            if "GroupsEdgesNotFound" not in type(e).__name__:
                raise
            episodes = []
        listed = set(TOKEN.findall("\n".join(e.content for e in episodes)))
        result = await g.driver.execute_query("MATCH ()-[r:RELATES_TO]->() RETURN r.fact AS f")
        direct = set(TOKEN.findall("\n".join(x["f"] for x in result.records)))
        return sorted(listed), sorted(direct)

    if action in ("checkpoint", "raw"):  # the neo4j driver alone, no Graphiti
        from neo4j import GraphDatabase

        d = GraphDatabase.driver(f"bolt://127.0.0.1:{port}")

        def query(text, db="neo4j"):
            with d.session(database=db) as session:
                return [r.data() for r in session.run(text)]

        if action == "checkpoint":
            d.verify_connectivity()
            real.write("ready\n")
            real.flush()
            sys.stdin.readline()
            begin = time.monotonic()
            time.sleep(float(rest[0]))
            called = time.monotonic()
            try:
                out = {"answer": query("CALL db.checkpoint()")}
            except Exception as e:
                out = {"error": f"{getattr(e, 'code', '')} {getattr(e, 'message', e)}"[:400]}
            say(real, {**out, "called_at_s": round(called - begin, 2), "took_s": round(time.monotonic() - called, 2)})
        else:
            row, counted = {"opened": True}, set(json.loads(Path("counted.json").read_text()))
            try:
                row["status"] = {r["name"]: r["currentStatus"] for r in query("SHOW DATABASES", "system")}
            except Exception as e:
                row["status_error"] = repr(e)[:300]
            for key, text in (("episodes", "MATCH (e:Episodic) RETURN e.content AS v"),
                              ("facts", "MATCH ()-[r:RELATES_TO]->() RETURN r.fact AS v")):
                try:
                    values = [r["v"] for r in query(text)]
                    row[key] = len(values)
                    row[key + "_null"] = sum(v is None for v in values)
                    row["counted_in_" + key] = len(counted & set(TOKEN.findall("\n".join(v for v in values if v))))
                except Exception as e:
                    row[key + "_error"] = repr(e)[:300]
            say(real, row)
        d.close()
        return
    try:
        g = run(make())
        if action == "write":
            log, tag, pace, count, stop, pause = rest
            paced(log, tag, float(pace), int(count), Path(stop), Path(pause), lambda token, text: run(add(g, text)))
        else:
            listed, direct = run(listing(g))
            row = {"opened": True, "listed": listed, "direct": direct}
            if action == "open-save":
                token, text = fact(rest[0], 0)
                try:
                    run(add(g, text))
                    row["save"] = {"ok": True, "token": token}
                except Exception as e:
                    row["save"] = {"ok": False, "token": token, "error": repr(e)[:400]}
            say(real, row)
        run(g.close())
    except Exception as e:
        say(real, {"opened": False, "error": repr(e)[:900]})


MODEL_URL = None


def main():
    global MODEL_URL
    hosts = {"host-mem0": host_mem0, "host-bm": host_bm, "host-hs": host_hs, "host-graphiti": host_graphiti}
    if sys.argv[1] in hosts:
        return hosts[sys.argv[1]](sys.argv[2:])
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["fill", "safe", "slow"])
    ap.add_argument("system", nargs="?", default="graphiti")
    ap.add_argument("--facts", type=int, default=2000)
    ap.add_argument("--ways", default="stopped,clone,quiet,documented")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--checkpoint", default="default")
    ap.add_argument("--pace", type=float, default=0)
    ap.add_argument("--mode", default="a")
    ap.add_argument("--kbps", type=int, default=2000)
    ap.add_argument("--way", default="live")
    a = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(Path.home()).free / 2**30
    if free < 86:
        raise SystemExit(f"stop: {free:.0f} GB free")
    if a.system == "graphiti":
        MODEL_URL = fake_model_server()
    t = time.monotonic()
    fill(a.system, a.facts, MODEL_URL)
    if a.system == "graphiti":
        (Path(f"{build_dir('graphiti')}.template") / "model_url").write_text(MODEL_URL)
    failed = 0
    if a.command == "safe":
        for way in a.ways.split(","):
            for i in range(a.trials):
                try:
                    safe_trial(a.system, way, i)
                except Exception as e:
                    failed += 1
                    print("TRIAL FAILED:", a.system, way, i, clean(repr(e))[:1500], flush=True)
                    record({"trial_failed": repr(e)[:1500], "system": a.system, "way": way, "trial": i})
                    if failed > 1:
                        raise SystemExit("two trials failed")
    elif a.command == "slow":
        for i in range(a.trials):
            slow_trial(a.checkpoint, a.pace, a.mode, i, a.kbps, a.way)
    print(f"total {time.monotonic() - t:.0f} s", flush=True)


if __name__ == "__main__":
    main()
