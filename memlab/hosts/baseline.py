"""Host process of the three baseline stores (JSON lines on stdio): baseline.py KIND DATA.

Written the way an ordinary careful but not paranoid developer would write it: no fsync, no rename,
no lock of its own. Run as a script with -I, so it imports nothing from memlab.
"""
import json
import os
import re
import sqlite3
import sys
import uuid


def words(text):
    return set(re.findall(r"\w+", text.lower()))


def rank(query, texts, k):
    """Grep style: by the number of different words of the query found; no match, no hit."""
    wanted = words(query)
    scored = [(len(wanted & words(text)), text) for text in texts]
    scored.sort(key=lambda pair: -pair[0])  # stable: ties keep the store's order
    return [text for score, text in scored if score][:k]


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class MdFolder:
    """One Markdown file per fact; the record id is the file name."""

    def __init__(self, data):
        self.data = data

    def texts(self):
        names = sorted(n for n in os.listdir(self.data) if n.endswith(".md"))
        return [read(os.path.join(self.data, n)).strip() for n in names]

    def save(self, text):
        name = uuid.uuid4().hex + ".md"
        write(os.path.join(self.data, name), text + "\n")
        return name

    def search(self, query, k):
        return rank(query, self.texts(), k)

    def listing(self, token):
        return sum(token in text for text in self.texts())

    def delete(self, record):
        os.remove(os.path.join(self.data, record))
        return record

    def change(self, record, text):
        path = os.path.join(self.data, record)
        if not os.path.exists(path):
            raise KeyError(record)
        write(path, text + "\n")
        return record


class MdFile:
    """One MEMORY.md, read whole and written back whole; the record id is the line."""

    def __init__(self, data):
        self.path = os.path.join(data, "MEMORY.md")

    def lines(self):
        return [line for line in read(self.path).split("\n") if line]

    def save(self, text):
        content = read(self.path)
        if content and not content.endswith("\n"):
            content += "\n"
        line = f"- {text}"
        write(self.path, content + line + "\n")
        return line

    def search(self, query, k):
        return rank(query, self.lines(), k)

    def listing(self, token):
        return sum(token in line for line in self.lines())

    def delete(self, record):
        lines = self.lines()
        lines.remove(record)
        write(self.path, "".join(f"{line}\n" for line in lines))
        return record

    def change(self, record, text):
        lines = self.lines()
        line = f"- {text}"
        lines[lines.index(record)] = line
        write(self.path, "".join(f"{x}\n" for x in lines))
        return line


class SqliteFts5:
    """One FTS5 table with the default journal, synchronous and busy timeout (5 s); the id is the rowid."""

    def __init__(self, data):
        self.db = sqlite3.connect(os.path.join(data, "memory.db"))
        with self.db:
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memory USING fts5(text)")

    def save(self, text):
        with self.db:  # committed before the answer
            return self.db.execute("INSERT INTO memory(text) VALUES (?)", (text,)).lastrowid

    def search(self, query, k):
        match = " OR ".join(f'"{word}"' for word in sorted(words(query)))
        if not match:
            return []
        rows = self.db.execute("SELECT text FROM memory WHERE memory MATCH ? ORDER BY bm25(memory) LIMIT ?",
                               (match, k))
        return [row[0] for row in rows]

    def listing(self, token):
        return self.db.execute("SELECT count(*) FROM memory WHERE instr(text, ?)", (token,)).fetchone()[0]

    def delete(self, record):
        with self.db:
            if self.db.execute("DELETE FROM memory WHERE rowid = ?", (record,)).rowcount != 1:
                raise KeyError(record)
        return record

    def change(self, record, text):
        with self.db:
            if self.db.execute("UPDATE memory SET text = ? WHERE rowid = ?", (text, record)).rowcount != 1:
                raise KeyError(record)
        return record


STORES = {"md-folder": MdFolder, "md-file": MdFile, "sqlite-fts5": SqliteFts5}


def handle(store, request):
    op = request["op"]
    if op == "save":
        return {"id": store.save(request["text"])}
    if op == "change":
        return {"id": store.change(request["record"], request["text"])}
    if op == "delete":
        return {"id": store.delete(request["record"])}
    if op == "search":
        return store.search(request["query"], request["k"])
    if op == "listing":
        return store.listing(request["token"])
    if op == "settle":
        return "no-op"  # nothing works in the background
    raise ValueError(f"unknown operation {op}")


def answer(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def main(kind, data):
    os.makedirs(data, exist_ok=True)
    store = STORES[kind](data)
    answer({"ready": True})
    for line in sys.stdin:
        request = json.loads(line)
        if request["op"] == "close":
            return
        try:
            result = handle(store, request)
        except Exception as e:
            answer({"id": request["id"], "ok": False, "error": repr(e)})
        else:
            answer({"id": request["id"], "ok": True, "result": result})


if __name__ == "__main__":
    main(*sys.argv[1:])
