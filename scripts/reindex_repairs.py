#!/usr/bin/env python3
"""Does `basic-memory reindex --embeddings` repair a note that a restart did not repair?

One trial: kill the server right after the save was confirmed, until the note has no vector; start the server again
for 30 s; look; if the note is still without one, run the command; look again and search with a paraphrase.

  reindex_repairs.py --install VENV --cache FASTEMBED_CACHE --out DIR --trials 3
"""
import argparse
import json
import time
from pathlib import Path

import check_embedding_after_kill as c


def look(store):
    s = store.summary()
    return {"notes_without_vector": len(s["missing"]), "status": store.status()}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--install", type=Path, required=True)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--trials", type=int, default=3)
    a = p.parse_args()
    a.install, a.cache, a.out = a.install.resolve(), a.cache.resolve(), a.out.resolve()
    a.out.mkdir(parents=True)
    c.ARGS = a
    title, _, _, paraphrase = c.NOTES[0]
    done = tried = 0
    while done < a.trials and tried < 3 * a.trials:
        tried += 1
        store = c.pending_store(f"t{tried}")
        row = {"trial": tried, "after_kill": look(store)}
        server = c.Server(store)
        time.sleep(30)
        row["after_restart_30s"] = look(store)
        row["paraphrase_after_restart"] = server.search(paraphrase, "vector")
        server.close()
        if row["after_restart_30s"]["notes_without_vector"]:
            code, out = store.cli("reindex", "--embeddings")
            row["reindex"] = {"exit": code, "output": out.strip().splitlines()[-4:]}
            row["after_reindex"] = look(store)
            server = c.Server(store)
            row["paraphrase_after_reindex"] = server.search(paraphrase, "vector")
            server.close()
            done += 1
        row["wanted"] = title
        with open(a.out / "trials.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
