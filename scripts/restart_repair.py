#!/usr/bin/env python3
"""basic-memory: does a restart embed a note whose embedding was lost at a kill? Empty store against three notes. One trial per call.

    restart_repair.py --python VENV/bin/python --cache FASTEMBED --out FOLDER --store empty|stored|session --stop sigkill|sigterm --delay-ms 0 --trial 1

empty: the killed note is the first one. stored: three embedded notes from an earlier server run, then a fresh server.
session: three embedded notes written in the same server run. The database (with -wal, -shm) is copied right after the
server died, before the restart; FOLDER/record.json holds what each copy says about the note. No model but the embedder.
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "repro"))
from basic_memory_missing_embedding import OWN_WORDS, PARAPHRASE, TEXT, TITLE, Server, Store, doctor  # noqa: E402

OLD = [("Ferry timetable", "The winter ferry leaves the harbour at seven. Jonas keeps the printed timetable."),
       ("Piano tuning", "The piano was tuned in October. Leila paid the tuner in cash."),
       ("Bicycle repair", "The blue bicycle needs a new chain. Oskar ordered the part from a shop in Leiden.")]


def state(db, title=TITLE):
    """What a database copy says about one note. The copy is opened normally, so its -wal is read too."""
    con = sqlite3.connect(db)
    try:
        def ask(sql, *a):
            try:
                return con.execute(sql, a).fetchall()
            except sqlite3.OperationalError as e:
                if "no such table" in str(e):
                    return None
                raise
        ids = ask("SELECT id, vector_sync_deferred_at FROM entity WHERE title=?", title)
        if not ids:
            return {"entity": 0}
        n, marker = ids[0]
        chunks = ask("SELECT id, embedding_status FROM search_vector_chunks WHERE entity_id=?", n)
        vectors = ask("SELECT COUNT(*) FROM search_vector_embeddings_rowids v JOIN search_vector_chunks c ON c.id=v.rowid"
                      " WHERE c.entity_id=?", n)
        rows = ask("SELECT COUNT(*) FROM search_index WHERE entity_id=?", n)
        return {"entity": len(ids), "deferred_marker": marker, "search_rows": rows and rows[0][0],
                "chunks": None if chunks is None else sorted(s for _, s in chunks), "vectors": vectors and vectors[0][0]}
    finally:
        con.close()


def usable(seen):
    """The same test as Store.missing() of the filed script: a vector alone is not enough, search skips it while its chunk is `pending`."""
    return bool(seen.get("vectors")) and set(seen["chunks"]) == {"ready"}


def copy(store, folder):
    folder.mkdir(parents=True)
    for end in ("", "-wal", "-shm"):
        p = Path(str(store.db) + end)
        if p.exists():
            shutil.copy2(p, folder / p.name)
    work = folder / "read"  # opening a copy changes it: read a second one
    work.mkdir()
    for p in list(folder.glob(store.db.name + "*")):
        shutil.copy2(p, work / p.name)
    seen = state(work / store.db.name)
    shutil.rmtree(work)
    return seen


def write_old(server, store):
    for title, text in OLD:
        server.tool("bm_write", title=title, directory="facts", content=text)
    end = time.monotonic() + 60
    while store.missing() != (3, 0):
        if time.monotonic() > end:
            raise RuntimeError(f"old notes not embedded: {store.missing()}")
        time.sleep(0.2)
    time.sleep(2)


def wait_pending(store, seconds=5):
    """True as soon as the note's chunk row is `pending` (its text is cut, its vector not written); False if it is ready or never comes."""
    con = sqlite3.connect(f"file:{store.db}?mode=ro", uri=True, timeout=5)
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            try:
                rows = con.execute("SELECT c.embedding_status FROM search_vector_chunks c JOIN entity e ON e.id=c.entity_id"
                                   " WHERE e.title=?", (TITLE,)).fetchall()
            except sqlite3.OperationalError:
                rows = []
            if rows:
                return rows[0][0] == "pending"
        return False
    finally:
        con.close()


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--python", required=True)
    a.add_argument("--cache", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--store", required=True, choices=["empty", "stored", "session"])
    a.add_argument("--stop", required=True, choices=["sigkill", "sigterm", "close"])
    a.add_argument("--delay-ms", type=int, default=0)
    a.add_argument("--at-pending", action="store_true", help="signal when the note's chunk row is seen as pending, after the answer")
    a.add_argument("--trial", type=int, default=1)
    a = a.parse_args()
    out = Path(a.out).resolve() / f"{a.store}-{a.stop}-{'pending' if a.at_pending else f'{a.delay_ms}ms'}-{a.trial}"
    out.mkdir(parents=True)  # refuses to write over a trial
    work = Path(tempfile.mkdtemp(prefix="memlab-rr-")).resolve()
    try:
        store = Store(work, os.path.abspath(a.python), a.cache)
        server = Server(store)
        if a.store != "empty":
            write_old(server, store)
            if a.store == "stored":
                server.stop("close")
                server = Server(store)
        server.tool("bm_write", title=TITLE, directory="facts", content=TEXT)
        time.sleep(a.delay_ms / 1000)
        hit = wait_pending(store) if a.at_pending else None
        code, _ = server.stop(a.stop)
        dead = copy(store, out / "at-death")
        server = Server(store)
        time.sleep(30)
        after30 = copy(store, out / "after-30s")
        row = {"version": store.version, "store": a.store, "stop": a.stop, "delay_ms": a.delay_ms, "at_pending": hit, "trial": a.trial, "exit": code,
               "load": round(os.getloadavg()[0], 1), "at_death": dead, "after_restart_30s": after30,
               "lost_at_death": not usable(dead), "repaired": None if usable(dead) else usable(after30),
               "found_own_words": server.found(OWN_WORDS), "found_paraphrase": server.found(PARAPHRASE), "doctor": doctor(store)}
        server.stop("close")
        (out / "record.json").write_text(json.dumps(row, indent=1).replace(str(work), "<work>"))
        shutil.copy2(store.root / "server.stderr", out / "server.stderr")
        print(json.dumps(row).replace(str(work), "<work>"))
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
