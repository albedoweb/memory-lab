"""Which copy of a RUNNING memory store is safe? On Linux. Rules: docs/BACKUP.md, "Fifth round", part B.

Runs INSIDE the container made from scripts/backup_linux/Dockerfile (no network, the store on the container's own disk):

    python3 scripts/backup_linux.py --system mem0 --cases rsync:full,cp:10s-save --trials 3 [--first 1] [--jobs 2]

A case is TOOL:PACE. TOOL rsync (`rsync -a`) or cp (`cp -R`); PACE full (one save after another), 10s-random (one save
every 10 s, the copy starts at a random moment) or 10s-save (the copy starts when a save is sent). The safe ways:
documented, stopped, idle (rsync after 10 s without saves). The systems, the writer's facts and the reads are those of
backup_copy.py and backup_copy_servers.py. One JSON line a trial to $MEMLAB_OUT/linux.jsonl.
"""
import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS.parent))
import backup_copy as bc  # noqa: E402
import backup_copy_servers as bs  # noqa: E402
import backup_mem0_delete as md  # noqa: E402

SERVERS = ("hindsight", "graphiti")
TOOLS = ("rsync", "cp")
PACES = ("full", "10s-random", "10s-save")
SAFE = ("documented", "stopped", "idle")
EVERY = 10.0
N = {**bc.N, **bs.N}


def clone(source, target):
    subprocess.run(["cp", "-a", str(source), str(target)], check=True)


def patch():
    """What differs from the Mac: no sandbox-exec (the container has no network and nothing of ours), GNU cp, and the
    System V segments of a dead PostgreSQL go with the container."""
    bc.sandbox = lambda args: [str(a) for a in args]
    bc.clone = clone
    from memlab.adapters import basic_memory, hindsight
    basic_memory.BasicMemory.command = lambda self, *args: list(args)
    prepare = basic_memory.BasicMemory.prepare

    def prepare_with_cache(self):  # the adapter clones the model cache with the Mac's cp -c
        if not self.cache.exists():
            self.home.mkdir(parents=True, exist_ok=True)
            clone(self.cache_source, self.cache)
        prepare(self)

    basic_memory.BasicMemory.prepare = prepare_with_cache
    hindsight._segments = lambda: {}


def version_of(tool):
    return subprocess.run([tool, "--version"], capture_output=True, text=True).stdout.splitlines()[0]


def run_tool(argv):
    out = subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=300)
    return {"command": " ".join(str(a) for a in argv), "exit": out.returncode, "stderr": out.stderr[-1500:]}


def copy_argv(tool, source, target, folder=True):
    if tool == "cp":
        return ["cp", "-R", source, target]
    return ["rsync", "-a", f"{source}/" if folder else source, f"{target}/" if folder else target]


class Trial(bc.Trial):
    def __init__(self, name, case, number, n, slot):
        from memlab.facts import FactSource
        stamp = time.strftime("%H%M%S", time.gmtime())
        self.tool, _, self.pace = case.partition(":")
        self.case, self.name = case, name
        self.run = (bc.LAB / f"{name}-{case.replace(':', '-')}-t{number}-{stamp}").resolve()
        self.run.mkdir(parents=True)
        self.number, self.n = number, n
        self.source = FactSource(f"backup-linux/{name}/{case}/{number}")
        self.seeds = self.source.many(n)
        if name in SERVERS:
            self.system = {"hindsight": bs.Hindsight, "graphiti": bs.Graphiti}[name](self.run, slot)
            if name == "hindsight":  # the image has no en_US locale and initdb refuses an unknown one
                self.system.system.env["LANG"] = "C.UTF-8"
        else:
            self.system = {"basic-memory": bc.BM, "mem0": bc.Mem0}[name](self.run)
        self.writer_facts, self.ledger, self.errors, self.seed_ledger = [], [], [], []
        self.phases, self.mark = {}, time.monotonic()
        self.stop_writer, self.want, self.sending = threading.Event(), threading.Event(), threading.Event()
        self.in_flight = None

    def write(self):
        """bc.Trial.write with a pace, and a signal when a save is sent."""
        number, due = self.n, time.monotonic()
        while not self.stop_writer.is_set():
            fact = self.source.one()
            if self.pace.startswith("10s"):
                if self.stop_writer.wait(max(0.0, due - time.monotonic())):
                    return
                due = max(due + EVERY, time.monotonic())
            sent = self.in_flight = time.monotonic()
            if self.want.is_set():
                self.sending.set()
            try:
                ok, error = self.system.save(fact)
            except Exception as e:
                ok, error = False, repr(e)
            answered = time.monotonic()
            self.in_flight = None
            if ok:
                self.writer_facts.append(fact)
                self.ledger.append((number, sent, answered))
            else:
                self.errors.append({"n": number, "error": error[:300]})
                if len(self.errors) > 3:
                    return
            number += 1

    def reads(self, facts, sample, opened=True):
        base = bs.ServersTrial if self.name in SERVERS else bc.Trial
        return base.reads(self, facts, sample, opened)

    def words(self, label, said):
        base = bs.ServersTrial if self.name in SERVERS else bc.Trial
        return base.words(self, label, said)

    def wait_for(self, saves, writer):
        deadline = time.monotonic() + 120
        while len(self.ledger) < saves and writer.is_alive() and time.monotonic() < deadline:
            time.sleep(0.005)
        if len(self.ledger) < saves:
            raise RuntimeError(f"the writer saved {len(self.ledger)} of {saves}: {self.errors}")

    def missing(self, counted, numbers):
        """Numbers of the counted facts that the listing or the store of the opened copy lacks."""
        system, out = self.system, {}
        views = [("listing", system.listing)]
        if hasattr(system, "store_live"):
            views.append(("store", system.store_live))
        else:
            views.append(("store", lambda f: system.store(self.run / "data", f)))
        for name, fn in views:
            try:
                got = {f.token for f in fn(counted)}
                lost = [n for f, n in zip(counted, numbers) if f.token not in got]
                out[name] = {"missing": len(lost), "numbers": lost[:100]}
            except Exception as e:
                out[name] = {"error": repr(e)[:400]}
        return out

    def copy_store(self, data, copy):
        """Returns (start, end, what was run)."""
        system, run, case = self.system, self.run, self.case
        if case == "documented":
            if self.name == "hindsight":
                start, end, _, tool = system.good_copy(data, copy)
                commands = [{"command": f"hindsight-admin backup {copy}/backup.zip", "exit": 0,
                             "stderr": tool["said by backup"]}]
            elif self.name == "graphiti":
                start, end, _, tool = system.good_copy(data, copy)
                commands = [{"command": f"neo4j-admin database dump {db} --to-path={copy}", "exit": 0, "stderr": said}
                            for db, said in zip(("neo4j", "system"), tool["said by dump"])]
            else:
                start, end, order, _ = bc.good_copy(data, copy)
                commands = [{"command": f"sqlite3 -cmd '.timeout 30000' {data / n} \".backup '{copy / n}'\""
                             if bc.is_database(Path(n)) else f"cp -p {data / n} {copy / n}", "exit": 0, "stderr": ""}
                            for n, _ in order if not n.endswith(".md")]
            return start, end, commands
        tool = "cp" if self.tool == "cp" else "rsync"
        start = time.monotonic()
        commands = [run_tool(copy_argv(tool, data, copy))]
        if self.name == "hindsight" and system.instance().exists():
            commands.append(run_tool(copy_argv(tool, system.instance(), run / "copy-instance.json", folder=False)))
        return start, time.monotonic(), commands

    def go(self):
        system, run, case = self.system, self.run, self.case
        data, copy = run / "data", run / "copy"
        system.start("seed")
        system.seed(self.seeds, self.seed_ledger)
        self.phase("start and seed")
        writer = threading.Thread(target=self.write)
        writer.start()
        self.wait_for(5 if self.pace == "full" else 2 if self.pace else 3, writer)
        offline = case == "stopped" or (case == "documented" and self.name == "graphiti")
        if offline or case == "idle":
            self.stop_writer.set()
            writer.join()
            if offline:
                system.stop()
            else:
                time.sleep(EVERY)
        moment = None
        if self.pace == "10s-random":
            moment = random.uniform(0, EVERY)
            time.sleep(moment)
        elif self.pace == "10s-save":
            self.want.set()
            if not self.sending.wait(30):
                raise RuntimeError("no save was sent in 30 s")
        self.phase("writer until the copy")
        start, end, commands = self.copy_store(data, copy)
        self.phase("copy")
        self.stop_writer.set()
        writer.join()
        system.stop()
        self.phase("stop writer and system")

        every = self.seeds + self.writer_facts
        times = self.seed_ledger + self.ledger
        pairs = [(f, row[0]) for f, row in zip(every, times) if row[2] <= start]
        counted, numbers = [p[0] for p in pairs], [p[1] for p in pairs]
        during = [row for row in self.ledger if row[1] < end and row[2] > start]
        half = bc.SAMPLE // 2
        step = max(1, (len(counted) - half) // half)
        sample = counted[:-half][::step][:half] + counted[-half:]

        data.rename(run / "original")
        clone(run / "original", run / "original-read")
        original = {"acknowledged": len(every)}
        original["store"] = len(system.store(run / "original-read", every))
        if system.text:
            original["text"] = len(system.text(run / "original-read", every))
        valid = original["store"] == len(every) and original.get("text", len(every)) == len(every)
        files = bc.files_of(copy)
        size = {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}
        have = {str(p.relative_to(copy)) for p in files}
        lacking = [] if case == "documented" else [
            n for n in (str(p.relative_to(run / "original")) for p in bc.files_of(run / "original"))
            if n not in have and not n.endswith(bc.SIDE + (".md",))]
        extra = {}
        if self.name not in SERVERS:
            clone(copy, run / "integrity-read")
            extra["integrity of a copy of the copy"] = bc.integrity(system, run / "integrity-read")
        if self.name == "mem0":
            try:
                _, lost, check = md.rows_of(copy, run)
                extra["rows not found by id"] = lost
                extra["integrity_check of the copy"] = check
            except Exception as e:
                extra["rows not found by id"] = f"not readable: {e!r}"[:400]
        self.phase("check original and copy")

        stages, words, said = {}, {}, {}
        try:
            if self.name in SERVERS:
                system.place("good" if case == "documented" else case, copy)
            else:
                clone(copy, data)
        except Exception as e:
            said["start error"] = f"place: {e}"[:1500]
        if "start error" not in said:
            said = self.open("open")
        opened = system.client is not None
        stages["opening"] = self.reads(counted, sample, opened)
        if system.status and opened:
            said["status call"] = system.status()
        words["opening"] = self.words("open", said)
        short = bc.lost(stages["opening"])
        absent = {"at opening": self.missing(counted, numbers)} if short and opened else {}
        self.phase("open and read")
        if short and opened:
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
            again = self.open(label)
            got = self.reads(counted, sample, system.client is not None)
            words[label] = self.words(label, again)
            return got

        stages["after restart"] = restart("restart")
        if bc.lost(stages["after restart"]) and system.client:
            absent["after restart"] = self.missing(counted, numbers)
        self.phase("restart and read")

        repair = []
        if self.name == "basic-memory" and bc.lost(stages["after restart"]):
            system.stop()
            repair.append(system.cli("reindex", "--project", "main"))
            stages["after reindex"] = restart("reindexed")
            if bc.lost(stages["after reindex"]) or repair[-1]["exit"]:
                system.stop()
                repair.append(system.cli("reset", "--reindex", "--force", stdin="y\n"))
                stages["after reset --reindex"] = restart("reset")
            self.phase("documented repair and read")
        try:
            system.stop()
        except Exception as e:
            words["last stop"] = repr(e)[:400]

        rel = lambda t: round(t - start, 3)
        answered_before = [row[2] for row in self.seed_ledger + self.ledger if row[2] <= start]
        record = {
            "system": self.name, "case": case, "trial": self.number, "valid": valid,
            "arm": {"stopped": "clean", "idle": "idle"}.get(case, case),
            "versions": system.versions(), "tools": {"rsync": version_of("rsync"), "cp": version_of("cp")},
            "n": self.n,
            "copy": {"seconds": round(end - start, 3), "commands": commands, **size,
                     "saves answered between first and last read": len([r for r in self.ledger if start <= r[2] <= end]),
                     "saves in flight during the copy": len(during),
                     "save in flight at start": any(r[1] <= start < r[2] for r in self.ledger),
                     "s since the last answer": round(start - max(answered_before), 3),
                     "random moment s": moment and round(moment, 2)},
            "files of the original missing in the copy": lacking, "counted": len(counted), "original": original,
            **extra, "stages": stages, "counted facts missing": absent, "new save": new, "repair": repair,
            "said": words, "writer errors": self.errors, "phases s": self.phases,
            "ledger writer [n, sent, answered; s from copy start]": [[n, rel(a), rel(b)] for n, a, b in self.ledger][-12:],
        }
        record["verdict"] = bc.judge(record)
        self.keep = (not valid or new["save"] != "answered" or bool(absent)
                     or any(bc.lost(s) or "errors" in s for s in stages.values()))
        record["run kept"] = self.keep
        record["files in the copy [name, size]"] = [
            [str(p.relative_to(copy)), p.stat().st_size] for p in bc.files_of(copy) if p.suffix != ".md"]
        notes = [p.stat().st_size for p in bc.files_of(copy) if p.suffix == ".md"]
        record["notes in the copy [files, bytes]"] = [len(notes), sum(notes)]
        return record


def keep_why(record):
    """Why the run folder stays, or None: an unexpected result (damage after a safe way, an invalid trial) or the first
    example of its kind of damage."""
    if not record["run kept"]:
        return None
    verdict, case = record["verdict"], record["case"]
    if case in SAFE or not record["valid"]:
        return "contradicts the expected result"
    lost = sorted(k for k, v in verdict["facts"].items() if v != "all")
    rows = record.get("rows not found by id")
    kind = (f"{record['system']} {case.split(':')[0]}: {verdict['at opening']}, {verdict['afterwards']}, lost {lost}, "
            f"rows not by id {'unreadable' if isinstance(rows, str) else bool(rows)}")
    with bc._print_lock:
        seen = bc.LAB / "kinds.txt"
        if seen.exists() and kind in seen.read_text().splitlines():
            return None
        with open(seen, "a") as f:
            f.write(kind + "\n")
    return "first example of its kind"


def run_trial(name, case, number, n):
    trial, slot = None, bs.SLOTS.get()
    try:
        trial = Trial(name, case, number, n, slot)
        record = trial.go()
    except Exception as e:
        record = {"system": name, "case": case, "trial": number, "valid": False,
                  "failure": f"{type(e).__name__}: {e}"[:1500], "trace": traceback.format_exc()[-2000:]}
    finally:
        if trial:
            trial.stop_writer.set()
            system = trial.system
            try:
                system.stop()
            except Exception:
                pass
            procs = system.procs() if name in SERVERS else getattr(system, "procs", None) or system.system.procs
            procs.kill_all()
            if name == "graphiti":
                system.close()
            if name == "mem0":
                system.endpoint.close()
        bs.SLOTS.put(slot)
    if trial and "failure" not in record:
        why = keep_why(record)
        record["run kept"] = why and {"why": why, "folder": trial.run.name}
    text = bc.clean_text(json.dumps(record), trial.run if trial else bc.LAB)
    with bc._print_lock:
        bc.OUT.mkdir(parents=True, exist_ok=True)
        with open(bc.OUT / "linux.jsonl", "a", encoding="utf-8") as f:
            f.write(text + "\n")
        brief = {k: record.get(k) for k in ("case", "trial", "valid", "failure", "counted", "verdict", "phases s")}
        if "copy" in record:
            brief["copy"] = [record["copy"]["seconds"], [c["exit"] for c in record["copy"]["commands"]],
                             record["copy"]["saves in flight during the copy"]]
            brief["rows not by id"] = record.get("rows not found by id")
            brief["kept"] = record["run kept"]
        print(bc.clean_text(json.dumps(brief), trial.run if trial else bc.LAB), flush=True)
    # only now, with the record on disk, the big things go
    if trial and "failure" not in record:
        for extra in [*trial.run.glob("*-read*")]:
            shutil.rmtree(extra) if extra.is_dir() else extra.unlink()
        if not record["run kept"]:
            shutil.rmtree(trial.run)


def main():
    from concurrent.futures import ThreadPoolExecutor
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", required=True, choices=list(N))
    ap.add_argument("--cases", required=True, help="TOOL:PACE, documented, stopped, idle; several with commas")
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--first", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--n", type=int)
    a = ap.parse_args()
    cases = a.cases.split(",")
    known = {*SAFE, *(f"{t}:{p}" for t in TOOLS for p in PACES)}
    if set(cases) - known or not 1 <= a.trials <= 3 or not 1 <= a.jobs <= 2:
        sys.exit("unknown case or too much")
    patch()
    bc.OUT = Path(os.environ["MEMLAB_OUT"])
    work = [(a.system, case, t, a.n or N[a.system]) for case in cases for t in range(a.first, a.first + a.trials)]
    start = time.monotonic()
    with ThreadPoolExecutor(a.jobs) as pool:
        list(pool.map(lambda x: run_trial(*x), work))
    print(f"{len(work)} trials, {time.monotonic() - start:.0f} s", flush=True)


if __name__ == "__main__":
    main()
