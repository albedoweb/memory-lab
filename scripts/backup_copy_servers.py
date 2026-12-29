"""Which copy of a RUNNING memory store is safe? The two systems with a database server. Rules: docs/BACKUP.md.

    python3.12 one_run.py python3.12 scripts/backup_copy_servers.py \
        --system hindsight --arm rsync,slow --trials 2 [--first 1] [--jobs 2] [--n 200]

MEMLAB_SYSTEMS  installs (only read); the embedding model cache is MEMLAB_CACHE (default: cache/ beside the installs).
Trial, the copy tools and judge() come from backup_copy.py. Run folders are under lab/backup/; one JSON line a trial goes
to docs/checks/backup/<system>.jsonl. A run folder with a loss or an error stays, the rest are removed.
"""
import argparse
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS.parent))
import backup_copy as bc  # noqa: E402

ARMS = ("clean", "idle", "rsync", "slow", "slow-checkpoint", "walk-checkpoint",
        "snapshot", "good")
N = {"hindsight": 200, "graphiti": 100}
SLOW_TOTAL = 60.0  # the slow copy takes about this long: pause = SLOW_TOTAL / number of files
PORTS = range(18350, 18400)
SLOTS = queue.Queue()  # one block of ten ports for each trial that runs at once
for _slot in range(2):
    SLOTS.put(_slot)
# printed at every opening, also of a clean copy
NOISE = re.compile(r"spacy_models|Could not reach the Hub|vector incubator|SO_REUSEADDR|gql_status='01N52'")
NEO4J_WARN = re.compile(r" WARN ")
# lines of a database log that tell what it did at opening
RECOVERY = ("recover", "redo", "not properly shut", "interrupted", "PANIC", "FATAL", "invalid record", "checkpoint record")


def run_cmd(argv, env, cwd, timeout=180, stdin=None):
    out = subprocess.run([str(a) for a in argv], env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                         input=stdin)
    return {"exit": out.returncode, "out": out.stdout, "err": out.stderr}


def slow_copy(source, target, checkpoint=None, sent=None):
    """bc.slow_copy with the pause chosen from the number of files, so that the copy takes about SLOW_TOTAL.
    checkpoint: called in a thread of its own when a third and again when two thirds of the files are copied; `sent`
    (a list) gets one entry each."""
    files = bc.files_of(source)
    pause = SLOW_TOTAL / len(files)
    start = time.monotonic()
    order, vanished = [], []
    due, threads = {len(files) // 3: "one third", 2 * len(files) // 3: "two thirds"} if checkpoint else {}, []
    for i, path in enumerate(files):
        if i in due:
            entry = {"when": due[i], "files copied before": i}
            sent.append(entry)
            threads.append(threading.Thread(target=checkpoint, args=(entry,)))
            threads[-1].start()
        time.sleep(pause)
        rel = path.relative_to(source)
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(path, target / rel)
        except FileNotFoundError:
            vanished.append(str(rel))
            continue
        order.append((str(rel), time.monotonic()))
    for folder, dirs, _ in os.walk(source):  # the empty folders too: PostgreSQL does not start without them
        for d in dirs:
            out = target / Path(folder, d).relative_to(source)
            if not out.exists():
                out.mkdir(parents=True)
                shutil.copystat(Path(folder, d), out)
        shutil.copystat(folder, target / Path(folder).relative_to(source))
    end = time.monotonic()
    for thread in threads:
        thread.join(180)
    return start, end, order, {"vanished": vanished, "pause s": round(pause, 4), "files": len(files)}


def walk_copy(source, target, checkpoint, sent):
    """slow_copy that lists each folder only when it reaches it: the files of a folder by name, then its folders by name
    (the order of bc.files_of). A file or folder made after its folder was listed is not copied. The files are counted
    once at the start only to choose the pause and the moments of the two checkpoints."""
    total = len(bc.files_of(source))
    pause = SLOW_TOTAL / total
    due = {total // 3: "one third", 2 * total // 3: "two thirds"}
    order, listed, vanished, threads, done = [], [], [], [], []
    start = time.monotonic()

    def walk(folder, out):
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except FileNotFoundError:
            vanished.append(str(folder.relative_to(source)))
            return
        listed.append((str(folder.relative_to(source)), time.monotonic(), len(entries)))
        out.mkdir(exist_ok=True)
        folders = [e for e in entries if e.is_dir(follow_symlinks=False)]
        for e in entries:
            if e.is_dir(follow_symlinks=False):
                continue
            if len(done) in due:
                entry = {"when": due.pop(len(done)), "files copied before": len(done)}
                sent.append(entry)
                threads.append(threading.Thread(target=checkpoint, args=(entry,)))
                threads[-1].start()
            time.sleep(pause)
            rel = Path(e.path).relative_to(source)
            done.append(rel)
            try:
                shutil.copy2(e.path, target / rel)
            except FileNotFoundError:
                vanished.append(str(rel))
                continue
            order.append((str(rel), time.monotonic()))
        for e in folders:
            walk(Path(e.path), out / e.name)
        shutil.copystat(folder, out)

    walk(Path(source), Path(target))
    end = time.monotonic()
    for thread in threads:
        thread.join(180)
    return start, end, order, {"vanished": vanished, "pause s": round(pause, 4), "files": len(order),
                               "files at start": total, "listed": listed}


class Hindsight:
    name = "hindsight"
    text = None

    def __init__(self, run, slot):
        from memlab.adapters.hindsight import Hindsight as Adapter
        self.run = run
        base = PORTS[slot * 10]
        self.temp_port = base + 9
        self.system = Adapter(run, ports=range(base, base + 8))
        self.system.prepare()
        self.client = None

    def versions(self):
        return {"hindsight": self.system.version()}

    def start(self, label):
        self.client = self.system.open_client(label)

    def stop(self):
        if self.client:
            client, self.client = self.client, None
            client.close(60)

    def procs(self):
        return self.system.procs

    def save(self, fact):
        ack = self.client.save(fact, bc.TIMEOUT)
        return ack.ok, ack.error

    def seed(self, facts, ledger):
        for n, fact in enumerate(facts):
            sent = time.monotonic()
            ok, error = self.save(fact)
            if not ok:
                raise RuntimeError(f"seed save failed: {error}")
            ledger.append((n, sent, time.monotonic()))

    def listing(self, facts):
        texts, offset = [], 0
        while True:
            query = urlencode({"limit": 1000, "offset": offset})
            answer = self.system.http("GET", f"/v1/default/banks/memlab/memories/list?{query}", timeout=60)
            texts += [row["text"] for row in answer["items"]]
            offset += len(answer["items"])
            if not answer["items"] or offset >= answer["total"]:
                break
        body = "\n".join(texts)
        return [f for f in facts if f.token in body]

    def search(self, fact):
        # the query is the subject's name, not the question: with hundreds of near-equal sentences and no reranker a
        # question ranks its own fact 10th to 25th of ~200 results (seen in a clean copy), the name ranks it first
        return any(fact.token in text for text in self.client.search(fact.subject, 10, bc.TIMEOUT))

    # ----- the database itself -----

    def pg_bin(self, name):
        found = sorted((self.run / "home" / ".pg0" / "installation").glob(f"*/bin/{name}"))
        return found[-1]

    def sql(self, port, query):
        env = {**self.system.env, "PGPASSWORD": "hindsight"}  # pg0's own default, not a secret
        out = run_cmd([self.pg_bin("psql"), "-X", "-h", "127.0.0.1", "-p", port, "-U", "hindsight", "-d", "hindsight",
                       "-At", "-v", "ON_ERROR_STOP=1", "-c", query], env, self.run, timeout=120)
        if out["exit"]:
            raise RuntimeError(f"psql: {out['err'][-600:]}")
        return out["out"].splitlines()

    def tokens_of(self, lines, facts):
        body = "\n".join(lines)
        return [f for f in facts if f.token in body]

    def store_live(self, facts):
        return self.tokens_of(self.sql(self.system.pg_port, "SELECT text FROM memory_units"), facts)

    def counts(self, port):
        rows = self.sql(port, "SELECT 'units', count(*) FROM memory_units UNION ALL "
                              "SELECT 'documents', count(*) FROM documents UNION ALL "
                              "SELECT 'op ' || status, count(*) FROM async_operations GROUP BY status "
                              "UNION ALL SELECT 'last checkpoint', extract(epoch FROM checkpoint_time)::bigint "
                              "FROM pg_control_checkpoint()")
        return dict(row.rsplit("|", 1) for row in rows)

    def store(self, data, facts, info=None):
        """A PostgreSQL of our own on a folder that no system opens (a clone)."""
        log = data.parent / f"{data.name}.pg.log"
        options = (f"-p {self.temp_port} -c listen_addresses=127.0.0.1 -c unix_socket_directories='' -F")
        (data / "pg").chmod(0o700)
        started = run_cmd([self.pg_bin("pg_ctl"), "-D", data / "pg", "-l", log, "-o", options, "-w", "-t", "60",
                           "start"], self.system.env, self.run)
        if started["exit"]:
            tail = log.read_text(errors="replace")[-900:] if log.exists() else started["err"]
            raise RuntimeError(f"PostgreSQL does not start on this folder: {tail}")
        try:
            found = self.tokens_of(self.sql(self.temp_port, "SELECT text FROM memory_units"), facts)
            if info is not None:
                info.update(self.counts(self.temp_port))
        finally:
            run_cmd([self.pg_bin("pg_ctl"), "-D", data / "pg", "-m", "fast", "-w", "stop"], self.system.env, self.run)
        return found

    # ----- the forced checkpoint (our doing) and the check of the tables -----

    def checkpoint(self, entry):
        """CHECKPOINT in the running PostgreSQL; the proof is the redo position of pg_control before and after."""
        redo = "SELECT redo_lsn FROM pg_control_checkpoint()"
        try:
            entry["redo before"] = self.sql(self.system.pg_port, redo)[0]
            entry["sent"] = time.monotonic()
            entry["answer"] = self.sql(self.system.pg_port, "CHECKPOINT")
            entry["finished"] = time.monotonic()
            entry["redo after"] = self.sql(self.system.pg_port, redo)[0]
            entry["proved"] = entry["redo after"] != entry["redo before"]
        except Exception as e:
            entry["error"], entry["proved"] = repr(e)[:600], False

    def control_of(self, data):
        """pg_controldata of a folder nothing runs on (it only reads): where a recovery of it would start."""
        out = run_cmd([self.pg_bin("pg_controldata"), "-D", data / "pg"], self.system.env, self.run)
        return [line for line in out["out"].splitlines() if re.search("REDO location|checkpoint location|cluster state", line)]

    def check(self, data):
        """pg_amcheck (heaps and B-tree indexes) with our own PostgreSQL on a clone of the folder."""
        clone = self.run / f"check-read-{time.monotonic_ns()}"
        bc.clone(data, clone)
        (clone / "pg").chmod(0o700)
        log = self.run / f"{clone.name}.pg.log"
        options = f"-p {self.temp_port} -c listen_addresses=127.0.0.1 -c unix_socket_directories='' -F"
        ctl = [self.pg_bin("pg_ctl"), "-D", clone / "pg"]
        started = run_cmd([*ctl, "-l", log, "-o", options, "-w", "-t", "60", "start"], self.system.env, self.run)
        if started["exit"]:
            return {"not started": log.read_text(errors="replace")[-600:] if log.exists() else started["err"][-600:]}
        try:
            env = {**self.system.env, "PGPASSWORD": "hindsight"}
            out = run_cmd([self.pg_bin("pg_amcheck"), "-h", "127.0.0.1", "-p", self.temp_port, "-U", "hindsight",
                           "--install-missing", "--heapallindexed", "-d", "hindsight"], env, self.run, timeout=200)
        finally:
            run_cmd([*ctl, "-m", "fast", "-w", "stop"], self.system.env, self.run)
        text = (out["out"] + out["err"]).strip()
        return {"tool": "pg_amcheck --heapallindexed", "exit": out["exit"], "lines": len(text.splitlines()),
                "said": text[:1500]}

    def one_by_one(self, counted, times, start):
        """The counted facts that the listing or the store of the opened copy lacks, with when each was saved (seconds
        from the copy's start). times: (number, sent, answered) of each counted fact."""
        got, out = {}, {"counted": len(counted)}
        for view, fn in (("listing", self.listing), ("store", self.store_live)):
            try:
                got[view] = {f.token for f in fn(counted)}
            except Exception as e:
                out[f"{view} error"] = repr(e)[:700]
        missing = [{"n": row[0], "token": f.token, "sent": round(row[1] - start, 3), "answered": round(row[2] - start, 3),
                    **{f"in {view}": f.token in tokens for view, tokens in got.items()}}
                   for f, row in zip(counted, times) if any(f.token not in tokens for tokens in got.values())]
        out["missing"] = missing
        for view, tokens in got.items():
            out[f"missing from {view}"] = len(counted) - len(tokens)
        return out

    def tables(self):
        """File of each table and index that holds the facts, inside data/."""
        try:
            rows = self.sql(self.system.pg_port,
                            "SELECT c.relname, pg_relation_filepath(c.oid) FROM pg_class c WHERE c.relname IN "
                            "('memory_units','documents','chunks') OR c.oid IN (SELECT indexrelid FROM pg_index WHERE "
                            "indrelid IN ('memory_units'::regclass, 'documents'::regclass)) ORDER BY 1")
            return {name: f"pg/{path}" for name, path in (row.split("|", 1) for row in rows)}
        except Exception as e:
            return {"error": repr(e)[:400]}

    # ----- what the system says -----

    def status(self):
        counts = {s: self.system.http("GET", f"/v1/default/banks/memlab/operations?status={s}&limit=1")["total"]
                  for s in ("pending", "processing", "failed")}
        health = self.system.http("GET", "/health")
        return {"args": "health + operations", "exit": 0, "tail": json.dumps({"health": health, "operations": counts})}

    def log_files(self):
        pg = self.run / "data" / "pg"
        return [p for p in [pg / "start.log", *sorted((pg / "log").glob("*"))] if p.is_file()]

    # ----- the parts of the store outside data/ and the documented way -----

    def instance(self):
        return self.run / "home" / ".pg0" / "instances" / "hindsight" / "instance.json"

    def extra_copy(self, arm):
        """The pg0 instance file, copied by the arm's tool after the data folder."""
        source, target = self.instance(), self.run / "copy-instance.json"
        if not source.exists():
            return "no instance.json at copy time"
        if arm in ("slow", "slow-checkpoint", "walk-checkpoint"):
            shutil.copy2(source, target)
            return "copy2"
        if arm == "snapshot":
            bc.snapshot_copy(source, target)
            return "clonefile"
        out = run_cmd(["/usr/bin/rsync", "-a", source, target], None, self.run)
        return f"rsync exit {out['exit']} {out['err'].strip()[:200]}".strip()

    def admin(self, *args):
        argv = [self.system.install / "bin" / "python", "-I", "-B", self.system.install / "bin" / "hindsight-admin", *args]
        out = run_cmd(argv, self.system.env, self.run, timeout=200)
        return {"args": " ".join(str(a) for a in args if not str(a).startswith("/")), "exit": out["exit"],
                "tail": (out["out"] + out["err"])[-900:]}

    def good_copy(self, data, copy):
        copy.mkdir()
        start = time.monotonic()
        out = self.admin("backup", copy / "backup.zip")
        end = time.monotonic()
        if out["exit"]:
            raise RuntimeError(f"backup: {out['tail']}")
        return start, end, [], {"tool": "hindsight-admin backup", "said by backup": out["tail"]}

    def place(self, arm, copy):
        """The copy at the original path (data/ is moved away already). Returns what a restore said."""
        instance = self.instance()
        if instance.exists():
            instance.rename(self.run / "original-instance.json")
        data = self.run / "data"
        if arm != "good":
            bc.clone(copy, data)
            if (self.run / "copy-instance.json").exists():
                shutil.copy2(self.run / "copy-instance.json", instance)
            return None
        data.mkdir()
        self.start("new-store")  # a new, empty store; the server makes the tables
        restored = self.admin("restore", copy / "backup.zip", "--yes")
        self.stop()
        if restored["exit"]:
            raise RuntimeError(f"restore: {restored['tail']}")
        return restored

    def repair(self):
        return self.admin("repair-bank", "--all")


class Graphiti:
    name = "graphiti"
    text = None
    good_needs_stop = True  # Neo4j Community has no online backup: `database dump` wants the server stopped
    repair = None  # no other source to rebuild from: the graph is the source
    one_by_one = Hindsight.one_by_one

    def __init__(self, run, slot):
        from memlab.adapters import graphiti as adapter
        adapter.HOST = Path(__file__).resolve()  # our host: the adapter's plus one operation that returns all episodes
        self.run = run
        base = PORTS[slot * 10]
        self.temp_port = base + 9
        self.system = adapter.Graphiti(run, ports=range(base, base + 8))
        self.system.prepare()
        self.client = None

    def versions(self):
        return {"graphiti": self.system.version()}

    start, stop, procs, save, seed = (Hindsight.start, Hindsight.stop, Hindsight.procs, Hindsight.save, Hindsight.seed)

    def close(self):
        self.system.model.shutdown()
        self.system.model.server_close()

    def listing(self, facts):
        body = "\n".join(self.client.request("contents", 120))
        return [f for f in facts if f.token in body]

    def search(self, fact):
        return any(fact.token in text for text in self.client.search(fact.subject, 10, bc.TIMEOUT))

    # ----- the database itself -----

    def cypher(self, port, query, database="neo4j"):
        out = run_cmd([self.system.neo4j_home / "bin" / "cypher-shell", "-a", f"bolt://127.0.0.1:{port}", "-d", database,
                       "--format", "plain", query], self.system.env, self.run, timeout=120)
        if out["exit"]:
            raise RuntimeError(f"cypher-shell: {(out['err'] + out['out'])[-600:]}")
        return out["out"].splitlines()[1:]

    def store_live(self, facts):
        return Hindsight.tokens_of(self, self.cypher(self.system.bolt_port, "MATCH (e:Episodic) RETURN e.content"), facts)

    def counts(self, port):
        out = {}
        for name, query in (("episodes", "MATCH (e:Episodic) RETURN count(e)"),
                            ("entities", "MATCH (x:Entity) RETURN count(x)"),
                            ("facts", "MATCH ()-[r:RELATES_TO]->() RETURN count(r)")):
            out[name] = self.cypher(port, query)[0]
        return out

    def store(self, data, facts, info=None):
        """A Neo4j of our own on a folder that no system opens (a clone)."""
        conf = self.run / f"own-neo4j-{time.monotonic_ns()}"
        shutil.copytree(self.system.conf, conf / "conf")
        lines = (conf / "conf" / "neo4j.conf").read_text()
        lines = lines.replace(str(self.system.neo4j_data), str(data / "neo4j"))
        lines = lines.replace(str(self.run / "neo4j"), str(conf)).replace(str(self.system.bolt_port), str(self.temp_port))
        (conf / "conf" / "neo4j.conf").write_text(lines)
        log = conf / "console.log"
        env = {**self.system.env, "NEO4J_CONF": str(conf / "conf")}
        with open(log, "ab") as out:
            server = subprocess.Popen([str(self.system.neo4j_home / "bin" / "neo4j"), "console"], env=env, cwd=self.run,
                                      stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
        self.system.procs.adopt(server)
        try:
            deadline = time.monotonic() + 90
            while b"Started." not in log.read_bytes():
                if server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"Neo4j does not start on this folder: {log.read_text(errors='replace')[-900:]}")
                time.sleep(0.1)
            found = Hindsight.tokens_of(self, self.cypher(self.temp_port, "MATCH (e:Episodic) RETURN e.content"), facts)
            if info is not None:
                info.update(self.counts(self.temp_port))
        finally:
            if server.poll() is None:
                os.killpg(server.pid, signal.SIGTERM)
                server.wait(60)
            self.system.procs.kill(server.pid)
            shutil.rmtree(conf)
        return found

    # ----- the forced checkpoint (our doing) and the check of the store -----

    # Community has no db.checkpoint() ("There is no procedure with the name", seen in the timed trial), so Neo4j is
    # set to checkpoint by its own schedule and debug.log is read for what it did
    checkpoint = None
    INTERVAL = "db.checkpoint.interval.time=10s"

    def arrange(self, arm):
        if arm in ("slow-checkpoint", "walk-checkpoint"):
            with open(self.system.conf / "neo4j.conf", "a") as f:
                f.write(self.INTERVAL + "\n")

    def scheduled(self, start, end):
        """Checkpoints of the database `neo4j` that debug.log says started or completed during the copy (wall clock)."""
        out, begun = [], None
        for line in (self.run / "neo4j" / "logs" / "debug.log").read_text(errors="replace").splitlines():
            if "CheckPointerImpl] [neo4j/" not in line or "Scheduled checkpoint" not in line:
                continue
            at = datetime.strptime(line[:28], "%Y-%m-%d %H:%M:%S.%f%z").timestamp()
            if "checkpoint started" in line:
                begun = {"sent": at, "debug.log": [line[:400]]}
            elif "checkpoint completed" in line and begun:
                begun["debug.log"].append(line[:400])
                if start <= at <= end:
                    out.append({"when": self.INTERVAL + " (our setting)", **begun, "finished": at, "proved": True})
                begun = None
        return out

    def control_of(self, data):
        return None

    def check(self, data):
        """neo4j-admin database check, server stopped, on a clone of the folder."""
        conf = self.run / f"check-read-{time.monotonic_ns()}"
        conf.mkdir()
        bc.clone(data, conf / "data")
        shutil.copytree(self.system.conf, conf / "conf")
        lines = (conf / "conf" / "neo4j.conf").read_text()
        lines = lines.replace(str(self.system.neo4j_data), str(conf / "data" / "neo4j"))
        lines = lines.replace(str(self.run / "neo4j"), str(conf))
        (conf / "conf" / "neo4j.conf").write_text(lines)
        env = {**self.system.env, "NEO4J_CONF": str(conf / "conf")}
        out = run_cmd([self.system.neo4j_home / "bin" / "neo4j-admin", "database", "check", "neo4j",
                       f"--report-path={conf}"], env, self.run, timeout=200)
        text = out["out"] + out["err"]
        bad = [line[:300] for line in text.splitlines() if re.search("ERROR|WARN|nconsisten|Exception", line)]
        return {"tool": "neo4j-admin database check", "exit": out["exit"], "said": bad[:10] or text.strip()[-400:],
                "ERROR lines": sum(" ERROR " in line for line in text.splitlines()), "end": text.strip()[-600:]}

    # ----- what the system says -----

    def status(self):
        rows = self.cypher(self.system.bolt_port, "SHOW DATABASES YIELD name, currentStatus, statusMessage", "system")
        online = all('"online"' in r for r in rows)
        return {"args": "SHOW DATABASES", "exit": 0 if online else 1, "tail": "; ".join(rows)}

    def log_files(self):
        logs = self.run / "neo4j" / "logs"
        return [p for p in (logs / "debug.log", logs / "neo4j.log") if p.is_file()]

    # ----- the documented way -----

    def admin(self, *args):
        out = run_cmd([self.system.neo4j_home / "bin" / "neo4j-admin", *args], self.system.env, self.run, timeout=180)
        return {"args": " ".join(str(a) for a in args if "/" not in str(a)), "exit": out["exit"],
                "tail": (out["out"] + out["err"])[-900:]}

    def good_copy(self, data, copy):
        copy.mkdir()
        start = time.monotonic()
        said = []
        for database in ("neo4j", "system"):
            out = self.admin("database", "dump", database, f"--to-path={copy}")
            if out["exit"]:
                raise RuntimeError(f"dump: {out['tail']}")
            said.append(out["tail"][-300:])
        return start, time.monotonic(), [], {"tool": "neo4j-admin database dump (server stopped)", "said by dump": said}

    def extra_copy(self, arm):
        return None

    def place(self, arm, copy):
        data = self.run / "data"
        if arm != "good":
            bc.clone(copy, data)
            return None
        for name in ("data", "transactions"):  # a new, empty store
            (data / "neo4j" / name).mkdir(parents=True)
        said = []
        for database in ("system", "neo4j"):
            out = self.admin("database", "load", database, f"--from-path={copy}", "--overwrite-destination=true")
            if out["exit"]:
                raise RuntimeError(f"load: {out['tail']}")
            said.append(out)
        return said


class ServersTrial(bc.Trial):
    def __init__(self, name, arm, number, n, slot):
        from memlab.facts import FactSource
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        self.run = (bc.LAB / f"{name}-{arm}-t{number}-{stamp}").resolve()
        bc.inside_lab(self.run)
        self.run.mkdir(parents=True)
        self.arm, self.number, self.n = arm, number, n
        self.source = FactSource(f"backup/{name}/{arm}/{number}")
        self.seeds = self.source.many(n)
        self.system = {"hindsight": Hindsight, "graphiti": Graphiti}[name](self.run, slot)
        self.writer_facts, self.ledger, self.errors, self.seed_ledger = [], [], [], []
        self.phases, self.mark = {}, time.monotonic()
        self.stop_writer = threading.Event()
        self.kept_logs = []

    def reads(self, facts, sample, opened=True):
        """bc.Trial.reads; the store is read from the running database, else from a clone with our own server."""
        system, out, errors = self.system, {}, {}

        def view(name, fn, wanted):
            try:
                out[name] = bc.word(fn(), wanted)
            except Exception as e:
                out[name] = "error"
                errors[name] = repr(e)[:700]

        if system.client:
            view("listing", lambda: len(system.listing(facts)), len(facts))
            view("search", lambda: sum(system.search(f) for f in sample), len(sample))
            view("store", lambda: len(system.store_live(facts)), len(facts))
        else:
            out["listing"] = out["search"] = "error"

            def stored():
                data = self.run / f"store-read-{time.monotonic_ns()}"
                bc.clone(self.run / "data", data)
                return len(system.store(data, facts))

            view("store", stored, len(facts))
        if errors:
            out["errors"] = errors
        return out

    def words(self, label, said):
        """What was said since this opening: stderr of the server and the database's own log."""
        stderr = "".join(p.read_text(errors="replace") for p in sorted((self.run / "stderr").glob("*.log"))
                         if p.name.startswith((f"{label}-", f"neo4j-{label}-")))
        log = ""
        for path in self.system.log_files():
            with open(path, "rb") as f:
                size = self.log_marks.get(path, 0)
                f.seek(size if path.stat().st_size >= size else 0)
                log += f.read().decode(errors="replace")
        for key, text in (("stderr", stderr), ("log", log)):
            lines = text.splitlines()
            bad = [line[:300] for line in lines
                   if (bc.BAD_WORDS.search(line) or NEO4J_WARN.search(line)) and not NOISE.search(line)]
            if bad:
                said[key] = bad[:12]
            said[f"{key} lines"] = len(lines)
        said["recovery"] = [line[:300] for line in (stderr + log).splitlines()
                            if any(w.lower() in line.lower() for w in RECOVERY) and "stale tasks" not in line and "% completed" not in line][:30]
        (self.run / f"said-{label}.log").write_text(f"--- stderr\n{stderr}\n--- database log\n{log}")
        return said

    def go(self):
        system, run, arm = self.system, self.run, self.arm
        data, copy = run / "data", run / "copy"
        if hasattr(system, "arrange"):
            system.arrange(arm)
        system.start("seed")
        system.seed(self.seeds, self.seed_ledger)
        self.phase("start and seed")
        writer = threading.Thread(target=self.write)
        writer.start()
        deadline = time.monotonic() + 60
        while len(self.ledger) < 5 and writer.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        offline = arm == "good" and getattr(system, "good_needs_stop", False)
        if arm in ("clean", "idle") or offline:
            self.stop_writer.set()
            writer.join()
            if arm == "clean" or offline:
                system.stop()
            else:
                time.sleep(10)
        self.phase("writer warm-up")
        status_at_copy = system.status() if system.client else None
        before_copy = {str(p.relative_to(data)) for p in bc.files_of(data)}
        checkpoints = []
        if arm == "slow":
            start, end, order, tool = slow_copy(data, copy)
        elif arm == "slow-checkpoint":
            start, end, order, tool = slow_copy(data, copy, system.checkpoint, checkpoints)
        elif arm == "walk-checkpoint":
            start, end, order, tool = walk_copy(data, copy, system.checkpoint, checkpoints)
            (run / "copy-order.json").write_text(json.dumps(
                {"read": [[n, round(t - start, 3)] for n, t in order],
                 "listed": [[n, round(t - start, 3), c] for n, t, c in tool["listed"]]}))
            tool["listed"] = [[n, round(t - start, 3), c] for n, t, c in tool["listed"]
                              if any(w in n for w in ("pg_wal", "global", "transactions", "base")) or n == "."]
        elif arm == "snapshot":
            start, end, order, tool = bc.snapshot_copy(data, copy)
        elif arm == "good":
            start, end, order, tool = system.good_copy(data, copy)
        else:
            start, end, order, tool = bc.rsync_copy(data, copy)
        if arm != "good":
            tool["instance file"] = system.extra_copy(arm)
        self.phase("copy")
        self.stop_writer.set()
        writer.join()
        system.stop()
        self.phase("stop writer and system")

        every = self.seeds + self.writer_facts
        times = self.seed_ledger + self.ledger
        counted = [f for f, row in zip(every, times) if row[2] <= start]
        between = [row for row in self.ledger if start <= row[2] <= end]
        half = bc.SAMPLE // 2
        step = max(1, (len(counted) - half) // half)
        sample = counted[:-half][::step][:half] + counted[-half:]

        data.rename(run / "original")
        bc.clone(run / "original", run / "original-read")
        info = {}
        original = {"acknowledged": len(every), "store": len(system.store(run / "original-read", every, info)), **info}
        valid = original["store"] == len(every)
        copied = {str(p.relative_to(copy)): p.stat().st_size for p in bc.files_of(copy)}
        kept = {str(p.relative_to(run / "original")) for p in bc.files_of(run / "original")}
        missing_files = [] if arm == "good" else sorted((before_copy & kept) - set(copied))
        self.phase("check original and copy")

        stages, words = {}, {}
        restore = None
        said = {}
        try:
            restore = system.place(arm, copy)
        except Exception as e:
            said["start error"] = f"place: {e}"[:1500]
        if "start error" not in said:
            said = self.open("open")
        opened = system.client is not None
        stages["opening"] = self.reads(counted, sample, opened)
        if opened:
            said["status call"] = system.status()
        detail = None
        if arm == "walk-checkpoint" and opened and hasattr(system, "one_by_one"):
            saved = {f.token: row for f, row in zip(every, times)}
            detail = system.one_by_one(counted, [saved[f.token] for f in counted], start)
            if hasattr(system, "tables"):
                read_at = {n: round(t - start, 3) for n, t in order}
                detail["tables [file, read at]"] = {name: [path, read_at.get(path)]
                                                    for name, path in system.tables().items()}
        words["opening"] = self.words("open", said)
        self.phase("open and read")
        time.sleep(30)
        stages["after 30 s"] = self.reads(counted, sample, opened)
        self.phase("wait 30 s and read")

        fresh = self.source.one()
        new = {}
        if system.client:
            ok, error = system.save(fresh)
            new["save"] = "answered" if ok else f"failed: {error[:400]}"
            try:
                new["found"] = system.search(fresh)
            except Exception as e:
                new["found"] = repr(e)[:300]
        else:
            new["save"] = "failed: not open"
        stages["after the new save"] = self.reads(counted, sample, opened)
        self.phase("new save and read")

        def restart(label):
            try:
                system.stop()
            except Exception as e:
                words[f"stop before {label}"] = repr(e)[:400]
            said = self.open(label)
            got = self.reads(counted, sample, system.client is not None)
            words[label] = self.words(label, said)
            return got

        stages["after restart"] = restart("restart")
        self.phase("restart and read")

        # openrsync gives up in the middle and leaves the folders at 755; PostgreSQL then refuses for that reason alone.
        # What anybody does next with that message: chmod 700 on the data folder. A step of ours, not a documented one.
        fixed = None
        pg = run / "data" / "pg"
        if not system.client and pg.is_dir() and pg.stat().st_mode & 0o077:
            fixed = {"mode of the data folder in the copy": oct(pg.stat().st_mode & 0o777)}
            pg.chmod(0o700)
            stages["after chmod 700"] = restart("chmod")
            said = words["chmod"]
            fixed["opens"] = system.client is not None
            if system.client:
                said["status call"] = system.status()
                fixed["at opening"] = "told" if "errors" in stages["after chmod 700"] else \
                    "log only" if said.get("stderr") or said.get("log") else "silent"
                ok, error = system.save(self.source.one())
                fixed["new save"] = "answered" if ok else f"failed: {error[:400]}"
                stages["after chmod 700, restart"] = restart("chmod-restart")
            fixed["facts"] = {k: v for k, v in stages["after chmod 700"].items() if k != "errors"}
            self.phase("chmod 700 and read")

        repair = []
        if system.repair and system.client and bc.lost(list(stages.values())[-1]):
            repair.append(system.repair())
            stages["after repair"] = restart("repaired")
            self.phase("documented repair and read")
        try:
            system.stop()
        except Exception as e:
            words["last stop"] = repr(e)[:400]

        rel = lambda t: round(t - start, 3)
        forced = None
        if arm in ("slow-checkpoint", "walk-checkpoint"):
            if hasattr(system, "scheduled"):  # wall clock in the log, monotonic here
                wall = time.time() - time.monotonic()
                checkpoints = system.scheduled(start + wall, end + wall)
                for entry in checkpoints:
                    for key in ("sent", "finished"):
                        entry[key] -= wall
            for entry in checkpoints:
                entry["inside the copy"] = bool(entry.get("proved") and entry.get("finished", end + 1) <= end)
                for key in ("sent", "finished"):
                    if key in entry:
                        entry[key] = rel(entry[key])
            watched = ("pg_control", "pg_wal", "pg_xact", "neostore", "transaction", "checkpoint")
            forced = {"forced by us": checkpoints,
                      "finished inside the copy": sum(e["inside the copy"] for e in checkpoints),
                      "read at (s from copy start)": [[n, rel(t)] for n, t in order if any(w in n for w in watched)][:200],
                      "control file of the original": system.control_of(run / "original"),
                      "control file of the copy": system.control_of(copy),
                      "check of the original": system.check(run / "original"),
                      "check of the opened copy": system.check(data) if data.exists() else None}
            if arm == "walk-checkpoint" and system.name == "hindsight" and opened:
                # the copy as it was made: our PostgreSQL recovers a clone of it, nothing else has written to it
                forced["check of a clone of the untouched copy"] = system.check(copy)
            self.phase("checks of the tables")
        if arm == "good":
            version = tool["tool"] + ", of the same install"
        elif arm == "walk-checkpoint":
            version = (f"our own copy (shutil.copy2) that lists each folder when it reaches it, {tool['pause s']} s before "
                       f"each file, {tool['files']} files")
        elif arm in ("slow", "slow-checkpoint"):
            version = f"our own file by file copy (shutil.copy2), {tool['pause s']} s before each of {tool['files']} files"
        elif arm == "idle":
            version = bc.tool_version("rsync")
        else:
            version = bc.tool_version(arm)
        network = run / "network.log"
        record = {
            "system": system.name, "arm": arm, "trial": self.number, "valid": valid,
            "versions": system.versions(), "tool": version, "n": self.n,
            "copy": {"seconds": round(end - start, 3), **tool,
                     "saves answered between first and last read": len(between),
                     "save in flight at start": any(r[1] < start < r[2] for r in self.ledger)},
            "status call before copy": status_at_copy,
            "files in copy": len(copied), "bytes in copy": sum(copied.values()),
            "files of the original missing in the copy": missing_files[:20], "counted": len(counted),
            "original": original, "stages": stages, "new save": new, "after chmod 700": fixed, "repair": repair, "restore": restore,
            "said": words, "writer errors": self.errors, "outside connects": network.exists(),
            "phases s": self.phases,
            "ledger": {"seeds": [self.n, rel(self.seed_ledger[0][1]), rel(self.seed_ledger[-1][2])],
                       "writer [saves, first answered, last answered; s from copy start]":
                           [len(self.ledger), rel(self.ledger[0][2]), rel(self.ledger[-1][2])]},
        }
        record["verdict"] = bc.judge(record)
        if forced:
            record["checkpoints"] = forced
            record["verdict"]["checkpoints inside the copy"] = forced["finished inside the copy"]
            if not forced["finished inside the copy"]:
                record["verdict"]["note"] = "no checkpoint inside"
        if detail:
            record["one by one"] = detail
            record["verdict"]["counted facts missing [listing, store]"] = [detail.get("missing from listing"),
                                                                           detail.get("missing from store")]
        if forced:
            checked = [forced.get(k) for k in ("check of the opened copy", "check of a clone of the untouched copy")]
            record["verdict"]["checker on the copy [exit]"] = [c.get("exit", "not started") for c in checked if c]
        if fixed:
            record["verdict"]["after chmod 700"] = fixed
        self.keep = (not valid or new["save"] != "answered" or bool(self.errors)
                     or any(bc.lost(s) or "errors" in s for s in stages.values())
                     or bool(detail and detail["missing"])
                     or bool(arm == "walk-checkpoint" and opened and forced
                             and any((forced.get(k) or {}).get("exit") for k in
                                     ("check of the opened copy", "check of a clone of the untouched copy"))))
        record["run kept"] = self.keep
        return record


def run_trial(name, arm, number, n):
    trial, slot = None, SLOTS.get()
    try:
        trial = ServersTrial(name, arm, number, n, slot)
        record = trial.go()
    except Exception as e:
        record = {"system": name, "arm": arm, "trial": number, "valid": False,
                  "failure": f"{type(e).__name__}: {e}"[:1500], "trace": traceback.format_exc()[-2000:]}
    finally:
        if trial:
            trial.stop_writer.set()
            try:
                trial.system.stop()
            except Exception:
                pass
            trial.system.procs().kill_all()
            if hasattr(trial.system, "close"):
                trial.system.close()
        SLOTS.put(slot)
    # the machine's name first: clean_text replaces the user name inside it and would leave the rest
    text = json.dumps(record).replace(os.uname().nodename, "HOST").replace(os.uname().nodename.split(".")[0], "HOST")
    text = bc.clean_text(text, trial.run if trial else bc.LAB)
    with bc._print_lock:
        bc.OUT.mkdir(parents=True, exist_ok=True)
        with open(bc.OUT / f"{name}.jsonl", "a", encoding="utf-8") as f:
            f.write(text + "\n")
        brief = {k: record.get(k) for k in ("arm", "trial", "valid", "failure", "n", "counted", "verdict", "phases s")}
        if "copy" in record:
            brief["copy"] = {k: record["copy"][k] for k in ("seconds", "saves answered between first and last read")}
            brief["kept"] = record["run kept"] and trial.run.name
        print(bc.clean_text(json.dumps(brief), trial.run if trial else bc.LAB), flush=True)
    if trial and "failure" not in record:
        if not trial.keep:
            shutil.rmtree(trial.run)
        else:  # the original, the untouched copy, what was said and what the system made of the copy
            for extra in trial.run.glob("*-read*"):
                shutil.rmtree(extra) if extra.is_dir() else extra.unlink()


def main():
    from concurrent.futures import ThreadPoolExecutor
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", required=True, choices=list(N))
    ap.add_argument("--arm", required=True, help="one arm or several with commas")
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--first", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--n", type=int)
    a = ap.parse_args()
    arms = a.arm.split(",")
    if set(arms) - set(ARMS) or not 1 <= a.trials <= 5 or not 1 <= a.jobs <= 2:
        sys.exit("unknown arm or too much")
    os.environ.setdefault("MEMLAB_CACHE", str(Path(os.environ["MEMLAB_SYSTEMS"]).resolve().parent / "cache"))
    work = [(a.system, arm, t, a.n or N[a.system])
            for t in range(a.first, a.first + a.trials) for arm in arms]
    start = time.monotonic()
    with ThreadPoolExecutor(a.jobs) as pool:
        list(pool.map(lambda x: run_trial(*x), work))
    print(f"{len(work)} trials, {time.monotonic() - start:.0f} s", flush=True)


def host(run):
    """memlab/hosts/graphiti_host.py, run by the Python of the install, with one operation more: "contents"."""
    from memlab.hosts import graphiti_host
    adapters_handle = graphiti_host.handle

    async def handle(graphiti, run, request):
        if request["op"] == "contents":
            return [e.content for e in await graphiti.nodes.episode.get_by_group_ids([graphiti_host.GROUP])]
        return await adapters_handle(graphiti, run, request)

    graphiti_host.handle = handle
    graphiti_host.main(run)


if __name__ == "__main__":
    if len(sys.argv) == 2 and not sys.argv[1].startswith("-"):  # started by the adapter as the host: RUN_DIR
        host(sys.argv[1])
    else:
        main()
