"""Which copy of a RUNNING memory store is safe? Rules: docs/BACKUP.md. First looks, not counted results.

    python3.12 one_run.py python3.12 scripts/backup_copy.py \
        --system basic-memory --arm rsync --trials 3 [--first 1] [--jobs 3] [--n 500]

MEMLAB_SYSTEMS  folder with the installs `basic-memory` and `mem0`; the fastembed cache is beside it (cache/).
Every trial has its own HOME, config and data in lab/backup/ of this folder; one JSON line a trial is appended to
docs/checks/backup/<system>.jsonl. Run folders with a loss or an error stay, the rest are removed.
"""
import argparse
import ctypes
import json
import os
import pty
import pwd
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parent
LAB = REPO / "lab" / "backup"
OUT = REPO / "docs" / "checks" / "backup"
ARMS = ("clean", "rsync", "slow", "main-only", "snapshot", "good", "idle", "idle-main", "cp")
# the writer has stopped and the system runs quietly when the copy is made: no overlap by design
IDLE = ("idle", "idle-main")
IDLE_WAIT = 10.0
# seed facts: large enough that a plain copy spans several saves (timed trials); `slow` pauses 3 s a file, so it
# overlaps with any N and takes a small one (with 500 notes one BM trial would take 25 min)
N = {"basic-memory": 500, "mem0": 2000}
N_SLOW = {"basic-memory": 30, "mem0": 2000}
SLOW_PAUSE = 3.0
SIDE = ("-wal", "-shm", "-journal")
PORTS = range(18300, 18350)
SAMPLE = 20
TIMEOUT = 120
BAD_WORDS = re.compile(r"\b(WARNING|ERROR|CRITICAL|Traceback)\b|malformed|corrupt|disk image", re.I)
USER = "memlab"
# printed at every opening, also of a clean copy: says nothing about the data
NOISE = re.compile(r"spacy_models")

_print_lock = threading.Lock()


def home_dir():
    return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()


def inside_lab(*paths):
    lab = (REPO / "lab").resolve()
    for p in paths:
        if not Path(p).resolve().is_relative_to(lab):
            raise SystemExit(f"refusing to run: {p} is outside the lab folder {lab}")


def sandbox(args):
    """No default memory folder of this Mac can be touched; nothing goes out but to localhost."""
    home = home_dir()
    deny = " ".join(f"(subpath {json.dumps(str(home / p))})"
                    for p in (".basic-memory", "basic-memory", ".mem0", ".claude", ".codex"))
    rules = (f'(version 1)(allow default)(deny file* {deny})(deny network-outbound (remote ip "*:*"))'
             '(allow network-outbound (remote ip "localhost:*"))')
    return ["/usr/bin/sandbox-exec", "-p", rules, *map(str, args)]


def files_of(folder):
    """Files in the order rsync takes them: in each folder the files by name, then the folders by name."""
    out = []

    def walk(d):
        entries = sorted(os.scandir(d), key=lambda e: e.name)
        out.extend(Path(e.path) for e in entries if not e.is_dir(follow_symlinks=False))
        for e in entries:
            if e.is_dir(follow_symlinks=False):
                walk(e.path)

    walk(folder)
    return out


def is_database(path):
    return path.suffix in (".db", ".sqlite")


def clone(source, target):
    subprocess.run(["/bin/cp", "-cRp", str(source), str(target)], check=True)


# ---------- the copy tools ----------

def rsync_copy(source, target, excludes=()):
    """rsync -a -v, its lines read through a terminal so that each name has the time it was printed."""
    args = ["/usr/bin/rsync", "-a", "-v", *[f"--exclude=*{x}" for x in excludes], f"{source}/", f"{target}/"]
    master, slave = pty.openpty()
    start = time.monotonic()
    proc = subprocess.Popen(args, stdout=slave, stderr=slave, stdin=subprocess.DEVNULL)
    os.close(slave)
    lines, buf = [], b""
    while True:
        try:
            block = os.read(master, 65536)
        except OSError:
            break
        if not block:
            break
        now = time.monotonic()
        buf += block
        *whole, buf = buf.split(b"\n")
        lines += [(line.decode(errors="replace").rstrip("\r"), now) for line in whole]
    code = proc.wait()
    end = time.monotonic()
    os.close(master)
    names = {str(p.relative_to(target)) for p in files_of(target)}
    order = [(line, at) for line, at in lines if line in names]
    said = [line for line, _ in lines if line.startswith(("rsync", "openrsync")) or "error" in line.lower()]
    return start, end, order, {"exit": code, "said": said}


def slow_copy(source, target):
    start = time.monotonic()
    order, vanished = [], []
    for i, path in enumerate(files_of(source)):
        if i:
            time.sleep(SLOW_PAUSE)
        rel = path.relative_to(source)
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(path, target / rel)
        except FileNotFoundError:
            vanished.append(str(rel))
            continue
        order.append((str(rel), time.monotonic()))
    return start, time.monotonic(), order, {"vanished": vanished}


def snapshot_copy(source, target):
    lib = ctypes.CDLL(None, use_errno=True)
    lib.clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    start = time.monotonic()
    code = lib.clonefile(str(source).encode(), str(target).encode(), 0)
    end = time.monotonic()
    if code != 0:
        raise OSError(ctypes.get_errno(), "clonefile failed")
    return start, end, [], {"call": "clonefile(folder)"}


def good_copy(source, target):
    """SQLite .backup for each database first, then the other files (without -wal/-shm/-journal)."""
    paths = [p for p in files_of(source) if not p.name.endswith(SIDE)]
    order = []
    start = time.monotonic()
    target.mkdir()
    for path in sorted(paths, key=lambda p: not is_database(p)):
        rel = path.relative_to(source)
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        if is_database(path):
            out = subprocess.run(["/usr/bin/sqlite3", "-cmd", ".timeout 30000", str(path),
                                  f".backup '{target / rel}'"], capture_output=True, text=True, timeout=120)
            if out.returncode or out.stderr:
                raise RuntimeError(f".backup of {rel}: {out.returncode} {out.stderr}")
        else:
            shutil.copy2(path, target / rel)
        order.append((str(rel), time.monotonic()))
    return start, time.monotonic(), order, {"tool": "sqlite3 .backup, then copy2"}


def cp_run(*args):
    out = subprocess.run(["/bin/cp", *map(str, args)], capture_output=True, text=True, timeout=300)
    return out.returncode, out.stderr.splitlines()[:8]


def cp_copy(source, target):
    """cp -Rp of the whole folder; it does not compare what it copied."""
    start = time.monotonic()
    code, said = cp_run("-Rp", source, target)
    return start, time.monotonic(), [], {"exit": code, "said": said}


def main_only_cp(source, target):
    """cp -p file by file, every file except -wal/-shm/-journal."""
    paths = [p for p in files_of(source) if not p.name.endswith(SIDE)]
    order, code, said = [], 0, []
    start = time.monotonic()
    for path in paths:
        rel = path.relative_to(source)
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        got, lines = cp_run("-p", path, target / rel)
        code, said = code or got, (said + lines)[:8]
        if not got:
            order.append((str(rel), time.monotonic()))
    return start, time.monotonic(), order, {"exit": code, "said": said}


def tool_version(arm):
    def first(argv):
        return subprocess.run(argv, capture_output=True, text=True).stdout.strip()

    if arm in ("cp", "idle-main"):
        flags = "-Rp of the folder" if arm == "cp" else "-p, file by file"
        return f"/bin/cp {flags}, macOS " + first(["/usr/bin/sw_vers", "-productVersion"])
    if arm in ("clean", "rsync", "main-only", "idle"):
        return "rsync -a: " + first(["/usr/bin/rsync", "--version"]).replace("\n", ", ")
    if arm == "slow":
        return f"our own file by file copy (shutil.copy2), {SLOW_PAUSE:.0f} s between files"
    if arm == "snapshot":
        return "clonefile() on the folder, macOS " + first(["/usr/bin/sw_vers", "-productVersion"])
    return "sqlite3 " + first(["/usr/bin/sqlite3", "--version"]).split()[0]


# ---------- the two systems ----------

class BM:
    name = "basic-memory"

    def __init__(self, run):
        sys.path.insert(0, str(REPO))
        from memlab.adapters.basic_memory import BasicMemory

        class Isolated(BasicMemory):
            def command(self, *args):
                return sandbox(args)

        self.run = run
        self.system = Isolated(run, env_extra={"PYTHONDONTWRITEBYTECODE": "1"})
        self.system.prepare()
        inside_lab(self.system.home, self.system.data, self.system.config_dir, self.system.notes, self.system.cache)
        self.client = None

    def versions(self):
        return {"basic-memory": self.system.version()}

    def start(self, label):
        self.client = self.system.open_client(label)

    def stop(self):
        if self.client:
            client, self.client = self.client, None
            client.close(60)

    def save(self, fact):
        ack = self.client.save(fact, TIMEOUT)
        return ack.ok, ack.error

    def seed(self, facts, ledger):
        for n, fact in enumerate(facts):
            sent = time.monotonic()
            ok, error = self.save(fact)
            if not ok:
                raise RuntimeError(f"seed save failed: {error}")
            ledger.append((n, sent, time.monotonic()))

    def title(self, fact):
        return f"{fact.attribute} of {fact.subject}"

    def listing(self, facts):
        titles, page = set(), 1
        while True:
            answer = self.client._json("bm_list", {"project": "main", "path": "facts", "page": page,
                                                   "page_size": 100}, TIMEOUT)
            titles |= {Path(n["file_path"]).stem for n in answer["nodes"] if n["type"] == "file"}
            if not answer.get("has_more"):
                break
            page += 1
        return [f for f in facts if self.title(f) in titles]

    def search(self, fact):
        return any(fact.token in text for text in self.client.search(fact.question, 10, TIMEOUT))

    def database(self):
        return self.system.config_dir / "memory.db"

    def store(self, data, facts):
        """Entities of the database (read only)."""
        db = sqlite3.connect(f"file:{data / 'config' / 'memory.db'}?mode=ro", uri=True, timeout=10)
        try:
            titles = {row[0] for row in db.execute("SELECT title FROM entity")}
        finally:
            db.close()
        return [f for f in facts if self.title(f) in titles]

    def text(self, data, facts):
        body = "".join(p.read_text(errors="replace") for p in sorted((data / "notes").rglob("*.md")))
        return [f for f in facts if f.token in body]

    def cli(self, *args, stdin="", timeout=300):
        out = subprocess.run(self.system.command(str(self.system.install / "bin/basic-memory"), *args),
                             env=self.system.env, cwd=self.run, capture_output=True, text=True, input=stdin,
                             timeout=timeout)
        return {"args": " ".join(args), "exit": out.returncode, "tail": (out.stdout + out.stderr)[-600:]}

    def status(self):
        return self.cli("status", "--project", "main", timeout=120)

    def log_files(self):
        return [self.system.config_dir / "basic-memory.log"]


class Mem0:
    name = "mem0"

    def __init__(self, run):
        sys.path.insert(0, str(REPO))
        sys.path.insert(0, str(SCRIPTS))
        import fail_endpoint
        import screen_embed_server as embedder
        import screen_mem0_model as model
        from memlab.procs import Procs, clean_env

        self.run = run
        self.home, self.data = run / "home", run / "data"
        self.install = Path(os.environ["MEMLAB_SYSTEMS"]).resolve() / "mem0"
        for folder in (self.home / "tmp", self.data / "mem0", run / "stderr"):
            folder.mkdir(parents=True, exist_ok=True)
        cache = self.home / "fastembed"
        clone(self.install.parent.parent / "cache" / "fastembed", cache)
        inside_lab(self.home, self.data, cache)
        fail_endpoint.MAX_ROWS = 10 ** 7
        embedder.FAKE_MODELS["text-embedding-3-small"] = 1536

        def chat(body):
            messages = body["messages"]
            return model.answer(messages[0]["content"], messages[-1]["content"], "literal")

        def embed(texts, body):
            return [embedder.fake_vector(body["model"], t) for t in texts]

        for port in PORTS:
            try:
                self.endpoint = fail_endpoint.Endpoint(chat=chat, embed=embed, port=port)
                break
            except OSError:
                continue
        else:
            raise RuntimeError("no free port")
        self.env = clean_env(self.home, {
            "MEM0_DIR": str(self.data / "mem0"), "MEM0_TELEMETRY": "False", "FASTEMBED_CACHE_PATH": str(cache),
            "HF_HUB_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1", "OPENAI_API_KEY": "sk-dummy-not-a-key",
            "OPENAI_BASE_URL": self.endpoint.url + "/v1"})
        self.procs, self.client, self.opened = Procs(), None, 0

    def versions(self):
        from importlib.metadata import distributions
        sites = [str(p) for p in self.install.glob("lib/python*/site-packages")]
        found = {d.metadata["Name"].lower(): d.version for d in distributions(path=sites)}
        return {n: found.get(n) for n in ("mem0ai", "qdrant-client", "fastembed", "openai")}

    def start(self, label):
        from memlab.adapter import StdioClient
        self.opened += 1
        argv = sandbox([self.install / "bin" / "python", "-I", "-B", Path(__file__).resolve(), "child", self.run])
        self.client = StdioClient(self.procs, argv, self.env, self.run,
                                  self.run / "stderr" / f"{label}-{self.opened}.log", start_timeout=180)

    def stop(self):
        if self.client:
            client, self.client = self.client, None
            client.close(60)

    def save(self, fact):
        from memlab.adapter import ClientError
        try:
            got = self.client.request("add", TIMEOUT, text=fact.sentence)
        except ClientError as e:
            return False, str(e)
        return got == [fact.sentence], "" if got == [fact.sentence] else f"add() returned {got}"

    def seed(self, facts, ledger):
        """Fifty sentences in one add(): the scripted model extracts each as a memory."""
        for at in range(0, len(facts), 50):
            batch = facts[at:at + 50]
            sent = time.monotonic()
            got = self.client.request("add", TIMEOUT, text=" ".join(f.sentence for f in batch))
            if sorted(got) != sorted(f.sentence for f in batch):
                raise RuntimeError(f"seed add returned {len(got)} of {len(batch)}")
            answered = time.monotonic()
            ledger += [(at + i, sent, answered) for i in range(len(batch))]

    def listing(self, facts):
        texts = set(self.client.request("listing", TIMEOUT))
        return [f for f in facts if f.sentence in texts]

    def search(self, fact):
        return any(fact.token in t for t in self.client.request("search", TIMEOUT, query=fact.question))

    def database(self):
        return self.data / "qdrant" / "collection" / "mem0" / "storage.sqlite"

    def store(self, data, facts):
        path = data / "qdrant" / "collection" / "mem0" / "storage.sqlite"
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        try:
            found = set()
            for (blob,) in db.execute("SELECT point FROM points"):
                found.update(m.decode() for m in re.findall(rb"is ([a-z]{10})\.", blob))
        finally:
            db.close()
        return [f for f in facts if f.token in found]

    text = None
    status = None

    def log_files(self):
        return []


def child(run, more=None):
    """Host of Mem0 (JSON lines on stdio), run by the Python of the install. more: {op: fn(memory, request)}."""
    import logging
    run = Path(run)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s %(message)s")
    protocol = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    def send(message):
        protocol.write(json.dumps(message) + "\n")
        protocol.flush()

    from mem0 import Memory
    from mem0.memory import setup, telemetry
    if telemetry.MEM0_TELEMETRY:
        raise SystemExit("Mem0 telemetry is on")
    if Path(setup.mem0_dir).resolve() != (run / "data" / "mem0").resolve():
        raise SystemExit("Mem0 uses another folder than the trial's")
    memory = Memory.from_config({
        "vector_store": {"provider": "qdrant", "config": {"path": str(run / "data" / "qdrant")}},
        "history_db_path": str(run / "data" / "history.db")})
    mine = {"user_id": USER}
    send({"ready": True})
    for line in sys.stdin:
        request = json.loads(line)
        op = request["op"]
        if op == "close":
            memory.close()
            return
        try:
            if more and op in more:
                result = more[op](memory, request)
            elif op == "add":
                result = [r["memory"] for r in memory.add(request["text"], user_id=USER)["results"]]
            elif op == "search":
                result = [r["memory"] for r in memory.search(request["query"], filters=mine)["results"]]
            else:
                result = [r["memory"] for r in memory.get_all(filters=mine, top_k=10 ** 6)["results"]]
        except Exception as e:
            logging.getLogger("host").error("%s failed: %r", op, e)
            send({"id": request["id"], "ok": False, "error": repr(e)})
        else:
            send({"id": request["id"], "ok": True, "result": result})


# ---------- a trial ----------

def word(got, wanted):
    if got is None:
        return "error"
    return "all" if got == wanted else "none" if not got else f"part {got}/{wanted}"


def integrity(system, folder):
    """PRAGMA integrity_check of every database of a SEPARATE clone (the install's Python: it has sqlite-vec)."""
    code = ("import sqlite3,sys,json\nout={}\nfor p in sys.argv[1:]:\n try:\n  db=sqlite3.connect(p)\n"
            "  try:\n   import sqlite_vec; db.enable_load_extension(True); sqlite_vec.load(db)\n"
            "  except ImportError: pass\n"
            "  out[p]=[r[0] for r in db.execute('PRAGMA integrity_check')][:5]\n"
            " except Exception as e: out[p]=[repr(e)]\nprint(json.dumps(out))")
    paths = [str(p) for p in files_of(folder) if is_database(p)]
    install = Path(os.environ["MEMLAB_SYSTEMS"]).resolve() / system.name
    out = subprocess.run([str(install / "bin/python"), "-I", "-B", "-c", code, *paths], capture_output=True,
                         text=True, timeout=300)
    if out.returncode:
        return {"error": out.stderr[-500:]}
    return {str(Path(p).relative_to(folder)): v for p, v in json.loads(out.stdout).items()}


def lost(stage):
    """A counted fact missing, or a view that answers with an error, anywhere: text, index (listing, search), store."""
    return any(v != "all" for k, v in stage.items() if k != "errors")


def judge(record):
    """The words of docs/BACKUP.md, from the record of one trial."""
    stages, arm = record["stages"], record["arm"]
    at, later, last = stages["opening"], stages["after restart"], list(stages.values())[-1]
    said = record["said"]["opening"]
    status = said.get("status call", {})
    if "start error" in said or all(at[v] == "error" for v in ("listing", "search")):
        opening = "refuses"
    elif "errors" in at or status.get("exit") or BAD_WORDS.search(status.get("tail", "")):
        opening = "told"
    elif said.get("stderr") or said.get("log"):
        opening = "log only"
    else:
        opening = "silent"
    works = record["new save"]["save"] == "answered"
    # a listing short at opening and complete 30 s later: the facts did not stay missing
    short = at["listing"] not in ("all", "error") and stages["after 30 s"]["listing"] == "all"
    verdict = {
        "overlap": None if arm == "clean" or arm in IDLE else bool(record["copy"]["saves answered between first and last read"]),
        "facts": {k: at[k] for k in ("listing", "search", "store", "text") if k in at},
        "at opening": opening,
        "afterwards": "works on" if works else "new save fails",
        "repair": "nothing to repair" if not lost(at) else "repairs itself" if not lost(later)
        else "repaired by the documented way" if record["repair"] and not lost(last) else "stays",
        "bad end": bool(opening in ("silent", "log only") and works and lost({**at, "listing": "all"} if short else at)),
    }
    if short:
        verdict["short at first"] = True
    if record["copy"].get("exit"):
        verdict["copy tool"] = f"error, exit {record['copy']['exit']}"
    if record["files of the original missing in the copy"]:
        verdict["files missing in the copy"] = record["files of the original missing in the copy"]
    if verdict["overlap"] is False:
        verdict["note"] = "no overlap"
    return verdict


class Trial:
    def __init__(self, name, arm, number, n):
        sys.path.insert(0, str(REPO))
        from memlab.facts import FactSource
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        self.run = (LAB / f"{name}-{arm}-t{number}-{stamp}").resolve()
        inside_lab(self.run)
        self.run.mkdir(parents=True)
        self.arm, self.number, self.n = arm, number, n
        source = FactSource(f"backup/{name}/{arm}/{number}")
        self.source = source
        self.seeds = source.many(n)
        self.system = (BM if name == "basic-memory" else Mem0)(self.run)
        self.writer_facts, self.ledger, self.errors, self.seed_ledger = [], [], [], []
        self.phases, self.mark = {}, time.monotonic()
        self.stop_writer = threading.Event()

    def phase(self, name):
        now = time.monotonic()
        self.phases[name] = round(now - self.mark, 2)
        self.mark = now

    def write(self):
        number = self.n
        while not self.stop_writer.is_set():
            fact = self.source.one()
            sent = time.monotonic()
            try:
                ok, error = self.system.save(fact)
            except Exception as e:
                ok, error = False, repr(e)
            if ok:
                self.writer_facts.append(fact)
                self.ledger.append((number, sent, time.monotonic()))
            else:
                self.errors.append({"n": number, "error": error[:300]})
                if len(self.errors) > 3:
                    return
            number += 1

    # ----- reading the opened copy -----

    def reads(self, facts, sample, opened=True):
        """{view: word} and the error texts. facts: the counted ones."""
        system, out, errors = self.system, {}, {}

        def view(name, fn, wanted):
            try:
                out[name] = word(fn(), wanted)
            except Exception as e:
                out[name] = "error"
                errors[name] = repr(e)[:400]

        if system.client:
            view("listing", lambda: len(system.listing(facts)), len(facts))
            view("search", lambda: sum(system.search(f) for f in sample), len(sample))
        else:
            out["listing"] = out["search"] = "error"

        def stored():
            data = self.run / "data"
            if not opened:  # the system never opened it: read a clone, not the copy under test
                data = self.run / f"store-read-{time.monotonic_ns()}"
                clone(self.run / "data", data)
            return len(system.store(data, facts))

        view("store", stored, len(facts))
        if system.text:
            view("text", lambda: len(system.text(self.run / "data", facts)), len(facts))
        if errors:
            out["errors"] = errors
        return out

    def open(self, label):
        """Start the system on data/. Returns what it said."""
        logs = {p: p.stat().st_size if p.exists() else 0 for p in self.system.log_files()}
        said = {}
        try:
            self.system.start(label)
        except Exception as e:
            said["start error"] = f"{type(e).__name__}: {e}"[:1500]
        self.log_marks = logs
        return said

    def words(self, label, said):
        stderr = "".join(p.read_text(errors="replace") for p in sorted((self.run / "stderr").glob(f"{label}-*.log")))
        log = ""
        for path, size in self.log_marks.items():
            if path.exists():
                with open(path, "rb") as f:
                    f.seek(size if path.stat().st_size >= size else 0)
                    log += f.read().decode(errors="replace")
        for key, text in (("stderr", stderr), ("log", log)):
            bad = [line[:300] for line in text.splitlines() if BAD_WORDS.search(line) and not NOISE.search(line)]
            if bad:
                said[key] = bad[:8]
            said[f"{key} lines"] = len(text.splitlines())
        return said

    # ----- the steps -----

    def go(self):
        system, run, arm = self.system, self.run, self.arm
        data, copy = run / "data", run / "copy"
        system.start("seed")
        system.seed(self.seeds, self.seed_ledger)
        self.phase("start and seed")
        writer = threading.Thread(target=self.write)
        writer.start()
        deadline = time.monotonic() + 120
        while len(self.ledger) < 5 and writer.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        if arm == "clean":
            self.stop_writer.set()
            writer.join()
            system.stop()
        quiet = {}
        if arm in IDLE:
            self.stop_writer.set()
            writer.join()
            time.sleep(IDLE_WAIT)
        if arm in IDLE or arm == "cp":  # what lay beside the databases when the copy began
            quiet["side files at start"] = {str(p.relative_to(data)): p.stat().st_size
                                            for p in files_of(data) if p.name.endswith(SIDE)}
        self.phase("writer warm-up")
        if arm == "slow":
            start, end, order, tool = slow_copy(data, copy)
        elif arm == "snapshot":
            start, end, order, tool = snapshot_copy(data, copy)
        elif arm == "good":
            start, end, order, tool = good_copy(data, copy)
        elif arm == "cp":
            start, end, order, tool = cp_copy(data, copy)
        elif arm == "idle-main":
            start, end, order, tool = main_only_cp(data, copy)
        else:
            start, end, order, tool = rsync_copy(data, copy, SIDE if arm == "main-only" else ())
        self.phase("copy")
        self.stop_writer.set()
        writer.join()
        system.stop()
        self.phase("stop writer and system")

        every = self.seeds + self.writer_facts
        times = self.seed_ledger + self.ledger
        counted = [f for f, row in zip(every, times) if row[2] <= start]
        between = [row for row in self.ledger if start <= row[2] <= end]
        step = max(1, (len(counted) - SAMPLE // 2) // (SAMPLE // 2))
        sample = counted[:-SAMPLE // 2][::step][:SAMPLE // 2] + counted[-SAMPLE // 2:]

        # the original is kept aside and read from a clone: every acknowledged fact must be there
        data.rename(run / "original")
        clone(run / "original", run / "original-read")
        original = {"acknowledged": len(every), "store": len(system.store(run / "original-read", every))}
        if system.text:
            original["text"] = len(system.text(run / "original-read", every))
        original["integrity"] = integrity(system, run / "original-read")
        valid = original["store"] == len(every) and original.get("text", len(every)) == len(every)
        copied = {str(p.relative_to(copy)): p.stat().st_size for p in files_of(copy)}
        missing_files = [n for n in (str(p.relative_to(run / "original")) for p in files_of(run / "original"))
                         if n not in copied and not n.endswith(SIDE + (".md",))]
        clone(copy, run / "integrity-read")
        check = integrity(system, run / "integrity-read")
        clone(copy, data)  # the copy at the original path; `copy` stays untouched
        self.phase("check original and copy")

        stages, words = {}, {}
        said = self.open("open")
        opened = system.client is not None
        stages["opening"] = self.reads(counted, sample, opened)
        if system.status and opened:
            said["status call"] = system.status()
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

        repair = []
        if system.name == "basic-memory":
            def missing(stage):
                return any(stage[v] != "all" for v in ("listing", "store"))

            system.stop()
            repair.append(system.cli("reindex", "--project", "main"))
            stages["after reindex"] = restart("reindexed")
            if missing(stages["after reindex"]) or repair[-1]["exit"]:
                system.stop()
                # --force skips the check for ANY `basic-memory mcp` on the machine; ours is stopped
                repair.append(system.cli("reset", "--reindex", "--force", stdin="y\n"))
                stages["after reset --reindex"] = restart("reset")
            self.phase("documented repair and read")
        try:
            system.stop()
        except Exception as e:
            words["last stop"] = repr(e)[:400]

        rel = lambda t: round(t - start, 3)
        record = {
            "system": system.name, "arm": arm, "trial": self.number, "valid": valid,
            "versions": system.versions(), "tool": tool_version(arm), "n": self.n,
            "copy": {"seconds": round(end - start, 3), **tool, **quiet,
                     "saves answered between first and last read": len(between),
                     "save in flight at start": any(r[1] < start < r[2] for r in self.ledger),
                     "order": [[n, rel(t)] for n, t in order if not n.endswith(".md")],
                     "notes read": [[rel(t) for n, t in order if n.endswith(".md")][i] for i in (0, -1)]
                     if any(n.endswith(".md") for n, _ in order) else None},
            "sizes": {**{k: v for k, v in copied.items() if not k.endswith(".md")},
                      "*.md": [sum(k.endswith(".md") for k in copied),
                               sum(v for k, v in copied.items() if k.endswith(".md"))]},
            "files of the original missing in the copy": missing_files, "counted": len(counted), "original": original, "integrity of a copy of the copy": check,
            "stages": stages, "new save": new, "repair": repair, "said": words, "writer errors": self.errors,
            "phases s": self.phases,
            "ledger": {"seeds": [self.n, rel(self.seed_ledger[0][1]), rel(self.seed_ledger[-1][2])],
                       "writer [n, sent, answered; s from copy start]": [[n, rel(a), rel(b)] for n, a, b in self.ledger]},
        }
        record["verdict"] = judge(record)
        # keep the folder when something is lost or wrong
        self.keep = (not valid or new["save"] != "answered" or any(lost(s) or "errors" in s for s in stages.values())
                     or any(v != ["ok"] for v in check.values()))
        record["run kept"] = self.keep
        return record


def clean_text(text, run):
    """Records are committed: no path, user or machine name of this Mac in them."""
    home = str(home_dir())
    systems = str(Path(os.environ["MEMLAB_SYSTEMS"]).resolve())
    for path, name in ((str(run), "RUN"), (systems, "SYSTEMS"), (str(REPO), "REPO"), (home, "HOME")):
        text = text.replace(path, name)
    for secret in (pwd.getpwuid(os.getuid()).pw_name, os.uname().nodename.split(".")[0]):
        text = re.sub(re.escape(secret), "X", text, flags=re.I)
    return text


def run_trial(name, arm, number, n):
    trial = None
    try:
        trial = Trial(name, arm, number, n)
        record = trial.go()
    except Exception as e:
        import traceback
        record = {"system": name, "arm": arm, "trial": number, "valid": False,
                  "failure": f"{type(e).__name__}: {e}"[:800], "trace": traceback.format_exc()[-1500:]}
    finally:
        if trial:
            trial.stop_writer.set()
            try:
                trial.system.stop()
            except Exception:
                pass
            procs = getattr(trial.system, "procs", None) or trial.system.system.procs
            procs.kill_all()
            if hasattr(trial.system, "endpoint"):
                trial.system.endpoint.close()
    text = clean_text(json.dumps(record), trial.run if trial else LAB)
    with _print_lock:
        OUT.mkdir(parents=True, exist_ok=True)
        with open(OUT / f"{name}.jsonl", "a", encoding="utf-8") as f:
            f.write(text + "\n")
        brief = {k: record.get(k) for k in ("arm", "trial", "valid", "failure", "n", "counted", "verdict", "phases s")}
        if "copy" in record:
            brief["copy"] = {k: record["copy"][k] for k in ("seconds", "saves answered between first and last read")}
            brief["kept"] = record["run kept"] and trial.run.name
        print(clean_text(json.dumps(brief), trial.run if trial else LAB), flush=True)
    if trial and "failure" not in record:
        if not trial.keep:
            shutil.rmtree(trial.run)
        else:  # the kept store: the original and the untouched copy are enough, plus what the system made of it
            for extra in trial.run.glob("*-read*"):
                shutil.rmtree(extra)
            shutil.rmtree(trial.run / "home" / "fastembed", ignore_errors=True)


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
    if a.arm == "rejudge":  # the verdicts again from the records, after a change of judge(); nothing is run
        path = OUT / f"{a.system}.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        rows.sort(key=lambda r: (ARMS.index(r["arm"]), r["trial"]))
        path.write_text("".join(json.dumps({**r, "verdict": judge(r)}) + "\n" for r in rows))
        return
    arms = a.arm.split(",")
    if set(arms) - set(ARMS) or not 1 <= a.trials <= 5 or not 1 <= a.jobs <= 4:
        sys.exit("unknown arm or too much")
    work = [(a.system, arm, t, a.n or (N_SLOW if arm == "slow" else N)[a.system])
            for arm in arms for t in range(a.first, a.first + a.trials)]
    start = time.monotonic()
    with ThreadPoolExecutor(a.jobs) as pool:
        list(pool.map(lambda x: run_trial(*x), work))
    print(f"{len(work)} trials, {time.monotonic() - start:.0f} s", flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["child"]:
        child(sys.argv[2])
    else:
        main()
