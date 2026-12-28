#!/usr/bin/env python3
"""Reads every trial of restart_repair.py again from the databases copied at death: restart_repair_table.py FOLDER... (record.json two levels down)

For each note without a usable embedding at death: what was left in the database, and did the restart repair it?
"Usable" is worked out here from the recorded states. The words `lost_at_death` and `repaired` in the records of December 28 are
not used: they took a vector whose chunk row was still `pending` for a usable one (11 trials).
"""
import collections
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path


def usable(seen):
    return bool(seen.get("vectors")) and set(seen["chunks"]) == {"ready"}


def left_over(folder):
    """(has a waiting relation_search_refresh row, chunk status or None, vector written, has a search_index row, deferred marker) of the last note."""
    with tempfile.TemporaryDirectory() as t:
        copy = Path(shutil.copytree(folder, Path(t) / "c"))
        con = sqlite3.connect(next(copy.glob("*.db")))
        try:
            note, deferred = con.execute("SELECT id, vector_sync_deferred_at FROM entity ORDER BY id DESC LIMIT 1").fetchone()
            refresh = con.execute("SELECT count(*) FROM relation_search_refresh WHERE entity_id=? AND publication_generation IS NULL", (note,)).fetchone()[0]
            chunk = con.execute("SELECT embedding_status FROM search_vector_chunks WHERE entity_id=?", (note,)).fetchone()
            vector = con.execute("SELECT count(*) FROM search_vector_embeddings_rowids v JOIN search_vector_chunks c ON c.id=v.rowid"
                                 " WHERE c.entity_id=?", (note,)).fetchone()[0]
            search = con.execute("SELECT count(*) FROM search_index WHERE entity_id=?", (note,)).fetchone()[0]
        finally:
            con.close()
    return bool(refresh), chunk and chunk[0], bool(vector), bool(search), bool(deferred)


def main():
    groups, causes = collections.defaultdict(lambda: [0, 0, 0]), collections.defaultdict(lambda: [0, 0])
    lost = []
    for root in sys.argv[1:]:
        for f in sorted(Path(root).glob("*/*/record.json")):
            r = json.loads(f.read_text())
            when = f"{r['delay_ms']} ms" if r.get("at_pending") is None else "chunk pending"
            g = groups[r["version"], r["store"], r["stop"], when]
            g[0] += 1
            if not usable(r["at_death"]):
                repaired = usable(r["after_restart_30s"])
                assert repaired == bool(r["found_paraphrase"]), f  # the search by meaning says the same
                g[1] += 1
                g[2] += repaired
                left = left_over(f.parent / "at-death")
                lost.append((r["version"], f.parent.name, *left, repaired))
                c = causes[left]
                c[0] += 1
                c[1] += repaired
    print("| version | store | stop | at | trials | no usable embedding at death | of these repaired by the restart |\n|---|---|---|---|---|---|---|")
    for k, v in sorted(groups.items()):
        print("| " + " | ".join(map(str, (*k, *v))) + " |")
    print("\n| refresh row waiting | chunk row | vector written | search row | deferred marker | notes | repaired |\n|---|---|---|---|---|---|---|")
    for k, v in sorted(causes.items(), key=str):
        print("| " + " | ".join(map(str, (*k, *v))) + " |")
    print("\n| version | trial | refresh row waiting | chunk row | vector written | search row | deferred marker | repaired |\n|---|---|---|---|---|---|---|---|")
    for v in lost:
        print("| " + " | ".join(map(str, v)) + " |")


if __name__ == "__main__":
    main()
