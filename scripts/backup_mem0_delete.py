"""What Mem0's own delete() and update() do in a `cp` copy whose primary key index misses rows. Rules: docs/BACKUP.md.

    python3.12 one_run.py python3.12 scripts/backup_mem0_delete.py [--copies 9] [--first 1]
    ... scripts/backup_mem0_delete.py --copy FOLDER [--clones 3]   (the same on clones of an existing damaged copy)

Up to --copies trials of the arm `cp` (backup_copy.py), until one copy opens in silence with rows that a table scan
finds and a lookup by id does not. On that copy: ROWS such rows are deleted, restart, ROWS others are updated, restart.
The same on healthy rows, on a second clone of the same copy. One JSON line a copy to
docs/checks/backup/mem0-delete.jsonl, with the calls and the answers word for word.
"""
import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import backup_copy as bc  # noqa: E402

ROWS = 3
TOKEN = re.compile(rb"is ([a-z]{10})\.")
MORE = {
    "items": lambda m, r: [[x["id"], x["memory"]] for x in m.get_all(filters={"user_id": bc.USER}, top_k=10 ** 6)["results"]],
    "get": lambda m, r: m.get(r["memory_id"]),
    "delete": lambda m, r: m.delete(r["memory_id"]),
    "update": lambda m, r: m.update(r["memory_id"], text=r["text"]),
    "history": lambda m, r: [{k: h.get(k) for k in ("event", "old_memory", "new_memory", "is_deleted")}
                             for h in m.history(r["memory_id"])],
}


class Mem0(bc.Mem0):
    def start(self, label):
        """bc.Mem0.start with this file as the host."""
        from memlab.adapter import StdioClient
        self.opened += 1
        argv = bc.sandbox([self.install / "bin" / "python", "-I", "-B", Path(__file__).resolve(), "child", self.run])
        self.client = StdioClient(self.procs, argv, self.env, self.run,
                                  self.run / "stderr" / f"{label}-{self.opened}.log", start_timeout=180)


def rows_of(folder, run):
    """On a clone: {token: {rows by a table scan, of them found by id}}, and integrity_check."""
    clone = run / f"store-read-{time.monotonic_ns()}"
    bc.clone(folder, clone)
    db = sqlite3.connect(clone / "qdrant" / "collection" / "mem0" / "storage.sqlite")
    try:
        out, lost = {}, []
        for key, blob in db.execute("SELECT id, point FROM points NOT INDEXED").fetchall():
            tokens = [t.decode() for t in TOKEN.findall(blob)]
            by_id = db.execute("SELECT rowid FROM points WHERE id = ?", (key,)).fetchall()
            for token in set(tokens):
                row = out.setdefault(token, {"by scan": 0, "found by id": bool(by_id), "key": key})
                row["by scan"] += 1
            if not by_id:
                lost.append(key)
        check = [r[0] for r in db.execute("PRAGMA integrity_check(200)")]
    finally:
        db.close()
        shutil.rmtree(clone)
    return out, len(lost), {"lines": len(check), "first": check[:4]}


class Calls:
    """Every call on the opened system with its answer, word for word."""

    def __init__(self, system, log):
        self.system, self.log = system, log

    def __call__(self, op, show=None, **args):
        entry = {"call": f"{op}({', '.join(f'{k}={v!r}' for k, v in args.items())})"}
        self.log.append(entry)
        try:
            result = self.system.client.request(op, bc.TIMEOUT, **args)
        except Exception as e:
            entry["error"] = f"{type(e).__name__}: {e}"[:900]
            return None
        entry["answer"] = show(result) if show else result
        return result


def sequence(trial, copy, facts, control):
    """delete ROWS rows, restart, update ROWS others, restart. Returns the calls and what was on disk after each step."""
    system, run = trial.system, trial.run
    data = run / "data"
    shutil.rmtree(data)
    bc.clone(copy, data)
    victims, edited = facts[:ROWS], facts[ROWS:2 * ROWS]
    new = {f.token: f.sentence.replace(f.token, trial.source.one().token) for f in edited}
    steps, state = [], {}

    def disk(label):
        found, lost, check = rows_of(data, run)
        state[label] = {"rows not found by id (whole table)": lost, "integrity_check": check,
                        "the rows of this test": {
                            f.token: {k: v for k, v in found.get(f.token, {"by scan": 0}).items() if k != "key"}
                            for f in victims + edited}}

    def open_(label):
        trial.log_marks = {}
        said = trial.open(label)
        said = trial.words(label, said)
        steps.append({"opening": label, "said": said})
        return system.client is not None

    def listed(label, call, ids):
        """One call of get_all(); what it holds for the rows of the test."""
        def show(items):
            texts = dict(items)
            return {"items": len(items), "these rows": {t: texts.get(i) for t, i in ids.items()}}
        return call("items", show)

    disk("copy")
    if not open_(f"{control}-first"):
        return {"steps": steps, "disk": state}
    call = Calls(system, steps)
    items = listed("before", call, {})
    ids = {f.token: next((i for i, text in items if text == f.sentence), None) for f in victims + edited}
    gone = {f.token: ids[f.token] for f in victims}
    kept = {f.token: ids[f.token] for f in edited}
    for f in victims:
        i = ids[f.token]
        steps.append({"row": f.token, "text": f.sentence, "id": i})
        call("get", memory_id=i)
        call("delete", memory_id=i)
        call("get", memory_id=i)
        call("history", memory_id=i)
    listed("after delete", call, gone)
    system.stop()
    disk("after delete")
    if not open_(f"{control}-after-delete"):
        return {"steps": steps, "disk": state}
    for f in victims:
        call("get", memory_id=ids[f.token])
    listed("after delete and restart", call, gone)
    for f in edited:
        i = ids[f.token]
        steps.append({"row": f.token, "text": f.sentence, "id": i, "new text": new[f.token]})
        call("update", memory_id=i, text=new[f.token])
        call("get", memory_id=i)
        call("history", memory_id=i)
    listed("after update", call, kept)
    system.stop()
    disk("after update")
    if not open_(f"{control}-after-update"):
        return {"steps": steps, "disk": state}
    for f in edited:
        call("get", memory_id=ids[f.token])
    listed("after update and restart", call, {**gone, **kept})
    system.stop()
    disk("after second restart")
    if open_(f"{control}-second-restart"):
        listed("third opening", call, {**gone, **kept})
        system.stop()
    return {"steps": steps, "disk": state}


def attempt(trial):
    """One `cp` copy of a running store; if it qualifies, the two sequences."""
    system, run = trial.system, trial.run
    data, copy = run / "data", run / "copy"
    system.start("seed")
    system.seed(trial.seeds, trial.seed_ledger)
    writer = threading.Thread(target=trial.write)
    writer.start()
    deadline = time.monotonic() + 120
    while len(trial.ledger) < 5 and writer.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    start, end, _, tool = bc.cp_copy(data, copy)
    trial.stop_writer.set()
    writer.join()
    system.stop()
    every = trial.seeds + trial.writer_facts
    counted = [f for f, row in zip(every, trial.seed_ledger + trial.ledger) if row[2] <= start]
    data.rename(run / "original")
    original_read = run / "original-read"
    bc.clone(run / "original", original_read)
    original = {"acknowledged": len(every), "store": len(system.store(original_read, every)),
                "integrity": bc.integrity(system, original_read)}
    record = {"system": "mem0", "arm": "cp-delete", "trial": trial.number, "valid": original["store"] == len(every),
              "versions": system.versions(), "tool": bc.tool_version("cp"), "n": trial.n, "counted": len(counted),
              "copy": {"seconds": round(end - start, 3), **tool,
                       "saves answered between first and last read": sum(start <= r[2] <= end for r in trial.ledger),
                       "side files in the copy": [p.name for p in bc.files_of(copy) if p.name.endswith(bc.SIDE)]},
              "original": original, "writer errors": trial.errors}

    bc.clone(copy, data)
    trial.log_marks = {}
    said = trial.open("open")
    opened = system.client is not None
    said = trial.words("open", said)
    listing = None
    if opened:
        try:
            listing = len(system.listing(counted))
        except Exception as e:
            said["listing error"] = repr(e)[:400]
    system.stop()
    record["opening"] = said
    silent = opened and listing is not None and not said.get("stderr") and "start error" not in said
    record["listing at opening"] = listing
    if not opened or listing is None:
        record["result"] = "does not open"
        return record
    found, lost, check = rows_of(copy, run)
    record["rows not found by id"], record["integrity_check of a clone of the copy"] = lost, check
    orphan = [f for f in counted if f.token in found and not found[f.token]["found by id"]]
    healthy = [f for f in counted if f.token in found and found[f.token]["found by id"]]
    if not silent or len(orphan) < 2 * ROWS:
        record["result"] = "opens, not silent" if not silent else f"opens in silence, {len(orphan)} rows not found by id"
        return record
    record["result"] = "qualifies"
    record["counted rows not found by id"] = len(orphan)
    record["not found by id"] = sequence(trial, copy, orphan, "orphan")
    data.rename(run / "data-after-orphan")
    data.mkdir()
    record["healthy rows (control)"] = sequence(trial, copy, healthy[len(healthy) // 3:], "healthy")
    return record


def sha(folder):
    base = Path(folder) / "qdrant" / "collection" / "mem0"
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(base.iterdir())}


def attempt_kept(trial, source):
    """The same question on a clone of an existing damaged copy (round two, `cp` trial 3); the source is only read."""
    system, run = trial.system, trial.run
    data, copy = run / "data", run / "copy"
    before = sha(source)
    bc.clone(source, copy)
    # the facts of that trial, drawn again from its seed: the seeds and the writer's facts in the order they were saved
    from memlab.facts import FactSource
    trial.source = FactSource("backup/mem0/cp/3")
    rows = [json.loads(line) for line in open(bc.OUT / "mem0.jsonl", encoding="utf-8")]
    old = [r for r in rows if r.get("arm") == "cp" and r.get("trial") == 3 and r.get("result") is None
           and r["verdict"]["at opening"] == "silent" and "qdrant/collection/mem0/storage.sqlite-journal" in r["sizes"]]
    if len(old) != 1:
        raise RuntimeError(f"{len(old)} records of that trial")
    every = trial.source.many(old[0]["original"]["acknowledged"])
    counted = every[:old[0]["counted"]]
    record = {"system": "mem0", "arm": "cp-delete-kept", "trial": trial.number, "valid": True,
              "source": "clone (cp -c -Rp) of the copy of round two, arm cp, trial 3", "versions": old[0]["versions"],
              "counted": len(counted), "source sha256 before": before,
              "side files in the copy": [p.name for p in bc.files_of(copy) if p.name.endswith(bc.SIDE)]}

    shutil.rmtree(data)  # Mem0() made an empty one; cp into an existing folder would put the copy inside it
    bc.clone(copy, data)
    trial.log_marks = {}
    said = trial.open("open")
    opened = system.client is not None
    said = trial.words("open", said)
    listing = None
    if opened:
        try:
            listing = len(system.listing(counted))
        except Exception as e:
            said["listing error"] = repr(e)[:400]
    system.stop()
    record["opening"], record["listing at opening"] = said, listing
    silent = opened and listing is not None and not said.get("stderr") and "start error" not in said
    found, lost, check = rows_of(copy, run)
    record["rows not found by id"], record["integrity_check of a clone of the copy"] = lost, check
    record["counted facts in the store"] = sum(f.token in found for f in counted)
    orphan = [f for f in counted if f.token in found and not found[f.token]["found by id"]]
    healthy = [f for f in counted if f.token in found and found[f.token]["found by id"]]
    record["counted rows not found by id"] = len(orphan)
    if not silent or len(orphan) < 2 * ROWS:
        record["result"] = "opens, not silent" if not silent else f"opens in silence, {len(orphan)} rows not found by id"
    else:
        record["result"] = "qualifies"
        record["not found by id"] = sequence(trial, copy, orphan, "orphan")
        data.rename(run / "data-after-orphan")
        data.mkdir()
        record["healthy rows (control)"] = sequence(trial, copy, healthy[len(healthy) // 3:], "healthy")
    record["source sha256 after"] = sha(source)
    return record


def run_attempt(number, source=None):
    trial = None
    try:
        trial = bc.Trial("mem0", "cp-delete", number, bc.N["mem0"])
        trial.system = Mem0(trial.run)
        record = attempt_kept(trial, source) if source else attempt(trial)
    except Exception as e:
        import traceback
        record = {"system": "mem0", "arm": "cp-delete-kept" if source else "cp-delete", "trial": number, "valid": False,
                  "failure": f"{type(e).__name__}: {e}"[:800], "trace": traceback.format_exc()[-1500:]}
    finally:
        if trial:
            trial.stop_writer.set()
            try:
                trial.system.stop()
            except Exception:
                pass
            trial.system.procs.kill_all()
            trial.system.endpoint.close()
    keep = record.get("result") == "qualifies" or "failure" in record
    record["run kept"] = keep
    text = bc.clean_text(json.dumps(record), trial.run if trial else bc.LAB)
    bc.OUT.mkdir(parents=True, exist_ok=True)
    with open(bc.OUT / "mem0-delete.jsonl", "a", encoding="utf-8") as f:
        f.write(text + "\n")
    brief = {k: record.get(k) for k in ("trial", "valid", "failure", "result", "rows not found by id", "listing at opening",
                                         "counted")}
    print(json.dumps({**brief, "kept": keep and trial.run.name}), flush=True)
    if trial and "failure" not in record:
        if not keep:
            shutil.rmtree(trial.run)
        else:
            for extra in trial.run.glob("*-read*"):
                shutil.rmtree(extra)
            shutil.rmtree(trial.run / "home" / "fastembed", ignore_errors=True)
    return record.get("result") == "qualifies"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--copies", type=int, default=9)
    ap.add_argument("--first", type=int, default=1)
    ap.add_argument("--copy", help="an existing damaged copy (only read): each trial works on a new clone of it")
    ap.add_argument("--clones", type=int, default=3)
    a = ap.parse_args()
    start = time.monotonic()
    if a.copy:
        for number in range(a.first, a.first + a.clones):
            run_attempt(number, Path(a.copy).resolve())
        print(f"{time.monotonic() - start:.0f} s", flush=True)
        return
    for number in range(a.first, a.copies + 1):
        if run_attempt(number):
            break
    else:
        print("no copy qualified", flush=True)
    print(f"{time.monotonic() - start:.0f} s", flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["child"]:
        bc.child(sys.argv[2], MORE)
    else:
        main()
