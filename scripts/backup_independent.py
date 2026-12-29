#!/usr/bin/env python3
"""Independent repeat of the backup claims (docs/BACKUP.md, fifth round, part A): own writer, own copy commands.

Driver (stdlib): backup_independent.py SYSTEM-COMMAND ...   Hosts (run by a system's own Python): host-NAME ...
Shared installs are read only; every store lives under lab/backup-ind/ of this folder.
"""
import argparse
import json
import os
import random
import shutil
import socket
import sqlite3
import string
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parent.parent
SHARED = ROOT.parent / "lead" / "lab"
WORK = ROOT / "lab" / "backup-ind"
OUT = ROOT / "docs" / "checks" / "backup" / "independent.jsonl"
PROXY = "http://127.0.0.1:9"
OUT_LOCK = threading.Lock()


def fact(tag, n):
    """One invented fact; the token is its identity."""
    r = random.Random(f"{tag}:{n}")
    token = "".join(r.choices(string.ascii_lowercase, k=10))
    name = " ".join("".join(r.choices("bdfgklmnprstv", k=1)[0] + r.choice("aeiou") + r.choice("lnrs")
                            for _ in range(2)).capitalize() for _ in range(2))
    attr = r.choice(["locker code", "badge word", "gate phrase", "parcel tag", "vault name", "radio sign"])
    return token, f"The {attr} of {name} is {token}."


def env_for(store, extra=None):
    """Environment from nothing: own HOME and TMPDIR, proxies to a closed port."""
    home = store / "home"
    (home / "tmp").mkdir(parents=True, exist_ok=True)
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(home), "TMPDIR": str(home / "tmp"),
           "LANG": "en_US.UTF-8", "DO_NOT_TRACK": "1", "NO_PROXY": "127.0.0.1,localhost",
           "no_proxy": "127.0.0.1,localhost"}
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env[name] = env[name.lower()] = PROXY
    env.update(extra or {})
    return env


def clean(text):
    """No home path and no machine name in a record."""
    host = socket.gethostname()
    text = text.replace(host, "$HOST").replace(host.split(".")[0], "$HOST")
    return text.replace(str(ROOT), "<work>").replace(str(ROOT.parent), "<work>S").replace(str(Path.home()), "$HOME")


def record(row):
    with OUT_LOCK:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(OUT, "a") as f:
            f.write(clean(json.dumps(row)) + "\n")
            f.flush()
            os.fsync(f.fileno())


def file_list(folder):
    """[[name, size]] of every file under a folder."""
    return sorted([str(p.relative_to(folder)), p.stat().st_size] for p in Path(folder).rglob("*") if p.is_file())


def prune(T, row, expected):
    """Called only after record(row): remove the trial's original, data and copy. Kept: every trial that contradicts
    the expected verdicts (or whose original is short), and the first whole example of each kind of damage."""
    T = Path(T)
    verdict, damaged = row.get("verdict"), row.get("damaged")
    if verdict is None:
        return
    why = None
    if not row.get("original_holds_all") or (expected and verdict not in expected):
        why = "unexpected"
    elif verdict != "whole" or damaged:
        kind = f"{row['system']}-{verdict}{'-damaged' if damaged else ''}"
        (WORK / "kinds").mkdir(parents=True, exist_ok=True)
        try:
            (WORK / "kinds" / kind).open("x").close()
            why = "example of " + kind
        except FileExistsError:
            pass
    if why:
        shutil.rmtree(T / "scratch", ignore_errors=True)
        kept = WORK / "kept" / f"{row['system']}-{row.get('batch')}-{T.name}-{int(time.time() * 1000)}"
        kept.parent.mkdir(parents=True, exist_ok=True)
        os.rename(T, kept)
        print("kept", clean(str(kept)), why, flush=True)
    else:
        shutil.rmtree(T, ignore_errors=True)


def events(log):
    if not log.exists():
        return []
    rows = []
    for line in log.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass  # a line being written
    return rows


def saves(rows):
    """[(token, begin, end or None, ok, id)] in order. A log holds several writers, each counting from 0, so
    begin and end are paired by their order, never by the number."""
    out = []
    for r in rows:
        if r["ev"] == "begin":
            out.append([r["token"], r["t"], None, False, None])
        else:
            out[-1][2:] = [r["t"], r["ok"], r.get("id")]
    return out


def answered(log, before=None):
    """[(token, id)] of the saves answered with success (before a moment)."""
    return [(token, ident) for token, _, end, ok, ident in saves(events(log))
            if end is not None and ok and (before is None or end < before)]


def clone(src, dst):
    subprocess.run(["/bin/cp", "-c", "-R", str(src), str(dst)], check=True)


# ---------------------------------------------------------------- Mem0

MEM0_PY = SHARED / "systems" / "mem0" / "bin" / "python"


def mem0_env(store):
    return env_for(store, {"MEM0_DIR": str(store / "data" / "mem0"), "MEM0_TELEMETRY": "False",
                           "FASTEMBED_CACHE_PATH": str(SHARED / "cache" / "fastembed"), "HF_HUB_OFFLINE": "1",
                           "OPENAI_API_KEY": "sk-dummy-not-a-key", "OPENAI_BASE_URL": PROXY + "/v1"})


def mem0_host(store, *args, **popen):
    argv = [str(MEM0_PY), "-I", "-B", str(HERE), "host-mem0", str(store), *map(str, args)]
    return subprocess.Popen(argv, env=mem0_env(store), cwd=store, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, **popen)


def mem0_call(store, *args, timeout=240):
    p = mem0_host(store, *args)
    try:
        out, err = p.communicate(timeout=timeout)
    finally:
        if p.poll() is None:
            p.kill()
    last = out.strip().splitlines()[-1] if out.strip() else ""
    try:
        answer = json.loads(last)
    except ValueError:
        answer = {"error": f"no answer, exit {p.returncode}"}
    answer["rc"], answer["stderr"] = p.returncode, err[-1500:]
    return answer


def host_mem0(store, action, *args):
    """Runs in the Mem0 venv. Library use as documented: Memory.from_config, add(infer=False), get_all, delete."""
    real = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    from mem0 import Memory

    def say(row):
        real.write(json.dumps(row) + "\n")
        real.flush()

    def open_memory():
        return Memory.from_config({
            "vector_store": {"provider": "qdrant", "config": {"path": f"{store}/data/qdrant",
                                                              "embedding_model_dims": 384}},
            "embedder": {"provider": "fastembed", "config": {"model": "BAAI/bge-small-en-v1.5",
                                                             "embedding_dims": 384}},
            "history_db_path": f"{store}/data/history.db"})

    def listed(m):
        return [(r["id"], r["memory"]) for r in m.get_all(filters={"user_id": "u"}, top_k=100000)["results"]]

    try:
        m = open_memory()
    except Exception as e:
        say({"opened": False, "error": repr(e)[:600]})
        return
    try:
        if action == "write":  # LOG TAG PACE COUNT STOPFILE
            log, tag, pace, count, stop = args[0], args[1], float(args[2]), int(args[3]), Path(args[4])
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
                    if stop.exists():
                        break
                    token, text = fact(tag, n)
                    t = time.monotonic()
                    first = t if first is None else first
                    note({"ev": "begin", "n": n, "token": token, "t": t})
                    try:
                        r = m.add(text, user_id="u", infer=False)["results"]
                        ok, ident = len(r) == 1 and r[0]["event"] == "ADD", r[0]["id"]
                    except Exception as e:
                        ok, ident = False, repr(e)[:200]
                    note({"ev": "end", "n": n, "ok": ok, "id": ident, "t": time.monotonic()})
            say({"opened": True, "written": True})
        elif action == "list":
            say({"opened": True, "memories": [t for _, t in listed(m)], "ids": [i for i, _ in listed(m)]})
        elif action == "open-save":  # TAG: listing at opening, then one new save
            before = listed(m)
            token, text = fact(args[0], 0)
            try:
                r = m.add(text, user_id="u", infer=False)["results"]
                saved = {"ok": len(r) == 1 and r[0]["event"] == "ADD", "token": token}
            except Exception as e:
                saved = {"ok": False, "token": token, "error": repr(e)[:400]}
            say({"opened": True, "memories": [t for _, t in before], "ids": [i for i, _ in before], "save": saved})
        elif action == "delete":  # POINT_ID
            had = any(i == args[0] for i, _ in listed(m))
            try:
                answer = m.delete(args[0])
                say({"opened": True, "listed_before": had, "answer": answer,
                     "listed_after": any(i == args[0] for i, _ in listed(m))})
            except Exception as e:
                say({"opened": True, "listed_before": had, "error": repr(e)[:400]})
        elif action == "has":
            say({"opened": True, "listed": any(i == args[0] for i, _ in listed(m))})
    finally:
        m.close()


def direct_read(copy):
    """The store itself, without Mem0: rows of the points table, read from a clone of the restored copy."""
    scratch = copy.parent / "scratch"
    shutil.rmtree(scratch, ignore_errors=True)
    clone(copy, scratch)
    db = scratch / "qdrant" / "collection" / "mem0" / "storage.sqlite"
    info = {"file": db.exists(), "rows": 0, "blobs": [], "integrity": None, "unindexed": []}
    if db.exists():
        con = None
        try:
            con = sqlite3.connect(db)
            info["integrity"] = [r[0] for r in con.execute("PRAGMA integrity_check(5)")]
            for ident, blob in con.execute("SELECT id, point FROM points NOT INDEXED"):
                info["blobs"].append(blob)
                info["rows"] += 1
            ids = [r[0] for r in con.execute("SELECT id FROM points NOT INDEXED")]
            info["unindexed"] = [i for i in ids if not con.execute(
                "SELECT count(*) FROM points WHERE id=?", (i,)).fetchone()[0]]
        except sqlite3.Error as e:
            info["error"] = str(e)
        finally:
            if con:
                con.close()
    return info


def mem0_fill(count):
    store = WORK / "mem0-template"
    if (store / "filled").exists():
        return store
    shutil.rmtree(store, ignore_errors=True)
    (store / "data").mkdir(parents=True)
    r = mem0_call(store, "write", store / "acks.jsonl", "fill", 0, count, store / "stop", timeout=600)
    if len(answered(store / "acks.jsonl")) != count:
        raise SystemExit(f"fill failed: {r}")
    (store / "filled").write_text("")
    return store


def copy_argv(tool, src, dst):
    if tool == "rsync":
        return ["/usr/bin/rsync", "-a", f"{src}/", f"{dst}/"]
    if tool == "cp":
        return ["/bin/cp", "-R", str(src), str(dst)]
    raise ValueError(tool)


def mem0_trial(template, tool, pace, mode, index, batch, keep_damaged=False):
    """One copy of a store that is being written. pace 0 = one save after another; mode a random, b with a save."""
    t = {"system": "mem0", "batch": batch, "tool": tool, "pace": pace, "mode": mode, "trial": index}
    phases, mark = {}, time.monotonic()

    def phase(name):
        nonlocal mark
        phases[name] = round(time.monotonic() - mark, 2)
        mark = time.monotonic()

    T = WORK / f"m-{batch}-{tool}-{int(pace)}-{mode}-{index}"
    shutil.rmtree(T, ignore_errors=True)
    T.mkdir(parents=True)
    clone(template / "data", T / "data")
    log = T / "acks.jsonl"
    shutil.copy(template / "acks.jsonl", log)
    base = len(answered(log))
    phase("clone")
    rng = random.Random(f"{batch}-{tool}-{pace}-{mode}-{index}")
    writer = mem0_host(T, "write", log, f"w-{batch}-{tool}-{pace}-{mode}-{index}", pace, 20000, T / "stop")
    try:
        def begun():
            return [r for r in events(log) if r["ev"] == "begin"][base:]
        deadline = time.monotonic() + 120
        while not begun():
            if writer.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("writer did not start: " + writer.communicate()[1][-800:])
            time.sleep(0.02)
        first = begun()[0]["t"]
        phase("writer_start")
        if not pace:
            time.sleep(rng.uniform(0.3, 2.0))
        elif mode == "a":
            time.sleep(max(0.0, first + pace + rng.uniform(0, pace) - time.monotonic()))
        else:
            due = first + pace * (1 if pace >= 30 else rng.choice([1, 2]))
            lead = rng.uniform(0.0, 0.02)
            while time.monotonic() < due - lead - 0.05:
                time.sleep(0.02)
            while time.monotonic() < due - lead:
                pass
        phase("wait_for_moment")
        argv = copy_argv(tool, T / "data", T / "copy")
        start = time.monotonic()
        done = subprocess.run(argv, capture_output=True, text=True, timeout=300)
        end = time.monotonic()
        phase("copy")
        time.sleep(0.2)
    finally:
        (T / "stop").write_text("")
        try:
            out, err = writer.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            writer.kill()
            out, err = writer.communicate()
    rows = events(log)
    mine = saves(rows)[base:]
    overlap = [x for x in mine if x[1] <= end and (x[2] or 1e18) >= start]
    last = max((r["t"] for r in rows if r["ev"] == "end" and r["t"] < start), default=None)
    counted = [x[0] for x in answered(log, before=start)]
    t.update(command=" ".join(argv).replace(str(T), "$T"), exit=done.returncode, stderr=done.stderr[-600:],
             copy_s=round(end - start, 3), saves_overlapping=len(overlap),
             in_flight_at_start=any(x[1] <= start <= (x[2] or 1e18) for x in mine),
             since_last_answer_s=None if pace == 0 and last is None else round(start - last, 3),
             counted=len(counted), writer_exit=writer.returncode,
             failed_saves=sum(r["ev"] == "end" and not r["ok"] for r in rows))
    phase("writer_stop")
    original = mem0_call(T, "list")
    have = "\n".join(original.get("memories", []))
    t["original_holds_all"] = bool(original.get("opened")) and all(c in have for c in counted)
    phase("check_original")
    # restore at the original path, same version
    os.rename(T / "data", T / "orig")
    copy = T / "copy"
    original_files = {str(p.relative_to(T / "orig")) for p in (T / "orig").rglob("*") if p.is_file()}
    copy_files = {str(p.relative_to(copy)) for p in copy.rglob("*") if p.is_file()} if copy.exists() else set()
    t["files_not_in_copy"] = sorted(original_files - copy_files)
    t["copy_files"] = file_list(copy)
    t["journals_in_copy"] = sorted(f for f in copy_files if f.endswith("-journal"))
    direct = direct_read(copy)
    blobs = b"\x00".join(direct.pop("blobs"))
    t["direct"] = {"file": direct["file"], "rows": direct["rows"], "integrity": direct["integrity"],
                   "error": direct.get("error"), "rows_not_in_id_index": len(direct["unindexed"]),
                   "counted_present": sum(c.encode() in blobs for c in counted)}
    clone(copy, T / "data")
    opened = mem0_call(T, "open-save", f"new-{batch}-{index}")
    t["opened"] = opened.get("opened")
    t["open_error"] = opened.get("error")
    t["open_stderr"] = opened.get("stderr", "")[-500:]
    if opened.get("opened"):
        found = "\n".join(opened["memories"])
        t["listed"] = len(opened["memories"])
        t["counted_listed"] = sum(c in found for c in counted)
        t["new_save"] = opened["save"]["ok"]
        again = mem0_call(T, "list")
        t["new_save_listed_after_restart"] = bool(again.get("opened")) and opened["save"]["token"] in "\n".join(
            again.get("memories", []))
    else:
        t["listed"], t["counted_listed"] = None, 0
    if not opened.get("opened"):
        t["verdict"] = "refused"
    elif t["counted_listed"] == len(counted):
        t["verdict"] = "whole"
    elif not t["listed"]:
        t["verdict"] = "empty"
    else:
        t["verdict"] = "partial"
    t["damaged"] = bool(direct.get("error")) or (direct["integrity"] not in (None, ["ok"]))
    phase("restore_and_checks")
    t["phases_s"] = phases
    record(t)
    print(json.dumps({k: t[k] for k in ("tool", "pace", "mode", "trial", "verdict", "damaged", "counted",
                                        "counted_listed", "copy_s", "saves_overlapping", "original_holds_all",
                                        "exit", "phases_s")}), flush=True)
    # disk: a copy the delete claim needs stays until that claim has run; everything else by the rule in prune()
    if keep_damaged and t["damaged"] and opened.get("opened") and direct["unindexed"]:
        (T / "keep").write_text("")
        for extra in ("orig", "scratch", "data"):
            shutil.rmtree(T / extra, ignore_errors=True)
    else:
        expected = None
        if not pace and tool == "rsync":
            expected = {"empty"}
        elif pace and not t["saves_overlapping"]:
            expected = {"whole"}
        prune(T, t, expected)
    return t


def mem0_delete_claim(T):
    """On a restored damaged copy: delete() a memory whose row the id index lacks, restart, look again."""
    copy = T / "copy"
    info = direct_read(copy)
    points = info["unindexed"]
    scratch = copy.parent / "scratch"
    con = sqlite3.connect(scratch / "qdrant" / "collection" / "mem0" / "storage.sqlite")
    blob = con.execute("SELECT point FROM points NOT INDEXED WHERE id=?", (points[0],)).fetchone()[0]
    con.close()
    shutil.rmtree(T / "data", ignore_errors=True)
    clone(copy, T / "data")
    # the memory id is read from the pickled point by the venv that wrote it
    code = "import pickle,sys; print(pickle.loads(sys.stdin.buffer.read()).id)"
    ident = subprocess.run([str(MEM0_PY), "-I", "-B", "-c", code], input=blob, capture_output=True,
                           env=mem0_env(T), check=True).stdout.decode().strip()
    deleted = mem0_call(T, "delete", ident)
    after = mem0_call(T, "has", ident)
    row = {"system": "mem0", "batch": "delete-claim", "store": T.name, "rows_not_in_index": len(points),
           "integrity": info["integrity"], "memory_id": ident, "listed_before": deleted.get("listed_before"),
           "delete_answer": deleted.get("answer"), "delete_error": deleted.get("error"),
           "listed_after_delete": deleted.get("listed_after"), "listed_after_restart": after.get("listed"),
           "delete_stderr": deleted.get("stderr", "")[-400:]}
    row["copy_files"] = file_list(copy)
    record(row)
    print(json.dumps({k: v for k, v in row.items() if k != "copy_files"}), flush=True)
    (T / "keep").unlink()
    prune(T, {"system": "mem0", "batch": "delete-claim", "verdict": "partial", "damaged": True,
              "original_holds_all": True}, None)


def pooled(jobs, parallel):
    """Run callables, at most `parallel` at once; an exception of one is recorded, not hidden."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(parallel) as pool:
        futures = [pool.submit(j) for j in jobs]
    for f in futures:
        if f.exception():
            print("TRIAL FAILED:", clean(repr(f.exception()))[:1500], flush=True)
            record({"trial_failed": repr(f.exception())[:1500]})


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "host-mem0":
        return host_mem0(sys.argv[2], *sys.argv[3:])
    ap = argparse.ArgumentParser()
    ap.add_argument("command")
    ap.add_argument("--tool", default="rsync")
    ap.add_argument("--pace", type=float, default=0)
    ap.add_argument("--mode", default="a")
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--parallel", type=int, default=1)
    ap.add_argument("--batch", default="main")
    ap.add_argument("--facts", type=int, default=2000)
    a = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(Path.home()).free / 2**30
    if free < 86:
        raise SystemExit(f"stop: {free:.0f} GB free")
    if a.command == "mem0":
        t0 = time.monotonic()
        template = mem0_fill(a.facts)
        print("fill/template seconds", round(time.monotonic() - t0, 1), flush=True)
        keep = a.batch.startswith("claim2")
        pooled([lambda i=i, tool=tool, mode=mode: mem0_trial(template, tool, a.pace, mode, i, a.batch, keep)
                for i in range(a.first, a.first + a.trials) for mode in a.mode.split(",")
                for tool in a.tool.split(",")], a.parallel)
        print("total seconds", round(time.monotonic() - t0, 1), flush=True)
    elif a.command == "mem0-delete":
        for T in sorted(WORK.glob("m-*")):
            if (T / "keep").exists():
                mem0_delete_claim(T)
    else:
        raise SystemExit("unknown command")


if __name__ == "__main__":
    main()
