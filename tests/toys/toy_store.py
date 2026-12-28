"""A toy memory system as a real separate process (JSON lines on stdio). MODE picks the defect.

correct: one append-only file, a lock, fsync, torn tail removed on open. The write is split in two parts
with a pause, so that a kill really does leave half a record on disk.
lazy: also correct, but like a system that answers before its file exists: the save goes to a journal, the
answer is sent, the store is written afterwards, and after a kill only settle() finishes that.
unranked: correct store, but the search ignores the question and returns the oldest k records.
forgets: correct store, but the search index lives in memory and is written only at a graceful stop.
stuck: correct store, but settle always fails.
vague: correct store, with a second search "by meaning" whose index is written after the answer.
solo: correct store, but a second process is refused at its start. solosave: at each of its saves.
unique: correct store, but a sentence that is already there is refused.
keepold: a change adds the new record and keeps the old one. earlychange: a change is answered before it is written.
upgradeloses: the current version loses every fourth record of a store that the previous one wrote.
small: keeps only the newest SMALL records.
"""
import contextlib
import fcntl
import json
import os
import re
import sys
import time
import uuid

MODE, DATA = sys.argv[1], sys.argv[2]
WHICH = sys.argv[3] if len(sys.argv) > 3 else "new"
FORMAT = os.path.join(DATA, "format")  # upgradeloses: which version wrote the store
SMALL = 60
STORE = os.path.join(DATA, "store.log")
INDEX = os.path.join(DATA, "index.log")  # keepsearch only
JOURNAL = os.path.join(DATA, "journal.log")  # lazy only
ID_INDEX = os.path.join(DATA, "ids.index")  # forgets only
MEANING = os.path.join(DATA, "meaning.log")  # vague only
OWNER = os.path.join(DATA, "owner.lock")  # solo, solosave only
REFUSED = "the store is already open in another process"
owner = None  # the held lock file
PAUSE = 0.02
LATE = 2.0
hidden = set()  # resurrect only: "deleted" in memory
indexed = set()  # forgets only: ids the search can see


@contextlib.contextmanager
def locked():
    if MODE == "rewrite":
        yield
        return
    with open(os.path.join(DATA, "lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def raw(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return b""


def records(path=STORE):
    """[(id, written at, text)]; a line is id|time|text."""
    found = []
    for line in raw(path).decode().split("\n"):
        parts = line.split("|", 2)
        if len(parts) == 3 and parts[0] not in hidden:
            found.append((parts[0], float(parts[1]), parts[2]))
    return found


def repair():
    """Under the lock a tail without a newline can only be from a writer that died."""
    data = raw(STORE)
    if data and not data.endswith(b"\n") and MODE not in ("tear", "rewrite"):
        os.truncate(STORE, data.rfind(b"\n") + 1)


def append(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, data[:-7])
        time.sleep(PAUSE)
        os.write(fd, data[-7:])
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(items):
    temp = f"{STORE}.{os.getpid()}"
    with open(temp, "wb") as f:
        f.write("".join(f"{i}|{at}|{text}\n" for i, at, text in items).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, STORE)


def save(ident, text):
    line = f"{ident}|{time.time()}|{text}\n".encode()
    with locked():
        repair()
        if MODE == "rewrite":
            items = records()
            time.sleep(PAUSE)
            replace(items + [(ident, time.time(), text)])
            return
        if MODE == "unique" and any(r[2] == text for r in records()):
            raise ValueError("already there")
        for _ in range(2 if MODE == "twice" else 1):
            append(STORE, line)
        if MODE == "keepsearch":
            append(INDEX, line)
        if MODE == "small" and len(records()) > SMALL:
            replace(records()[-SMALL:])


def change(ident, text):
    with locked():
        repair()
        items = records()
        if MODE == "keepold":
            items.append((uuid.uuid4().hex, time.time(), text))
        else:
            items = [(i, at, text if i == ident else old) for i, at, old in items]
        replace(items)


def upgrade():
    """Run at start by upgradeloses."""
    written_by = raw(FORMAT).decode()
    if WHICH == "new" and written_by == "old":
        print("migrating the store from format 1 to format 2", file=sys.stderr, flush=True)
        replace([r for n, r in enumerate(records()) if n % 4 != 1])
    if WHICH == "new" or not written_by:
        with open(FORMAT, "w") as f:
            f.write(WHICH)


def apply_journal():
    with locked():
        repair()
        stored = {r[0] for r in records()}
        for ident, _, text in records(JOURNAL):
            if ident not in stored:
                append(STORE, f"{ident}|{time.time()}|{text}\n".encode())
        if os.path.exists(JOURNAL):
            os.truncate(JOURNAL, 0)


def search(query, k, path=None):
    with locked():
        repair()
        items = records(path or (INDEX if MODE == "keepsearch" else STORE))
    if MODE == "never":
        items = []
    if MODE == "unranked":
        return [text for _, _, text in items[:k]]
    if MODE == "forgets":
        items = [r for r in items if r[0] in indexed]
    if MODE == "late":
        items = [r for r in items if time.time() - r[1] >= LATE]
    words = set(re.findall(r"\w+", query))
    scored = sorted(((len(words & set(re.findall(r"\w+", text))), text) for _, _, text in items),
                    key=lambda pair: -pair[0])
    return [text for score, text in scored[:k] if score]


def handle(request):
    op = request["op"]
    if op == "search":
        return search(request["query"], request["k"])
    if op == "meaning":
        return search(request["query"], request["k"], MEANING)
    if op == "listing":
        with locked():
            repair()
            return sum(request["token"] in text for _, _, text in records())
    if op == "delete":
        if MODE == "resurrect":
            hidden.add(request["record"])
        else:
            with locked():
                repair()
                replace([r for r in records() if r[0] != request["record"]])
        return {"id": request["record"]}
    if op == "settle":
        if MODE == "stuck":
            raise RuntimeError("background work is still pending")
        if MODE == "lazy":
            apply_journal()
            return "recovered"
        return "no-op"
    raise ValueError(f"unknown operation {op}")


def answer(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def main():
    global owner
    os.makedirs(DATA, exist_ok=True)
    if MODE in ("solo", "solosave"):
        owner = open(OWNER, "a")
        try:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            if MODE == "solo":
                sys.exit(REFUSED)
            owner = None
    with locked():
        repair()
        if MODE == "upgradeloses":
            upgrade()
    indexed.update(raw(ID_INDEX).decode().split())
    answer({"ready": True})
    for line in sys.stdin:
        request = json.loads(line)
        if request["op"] == "close":
            if MODE == "forgets":
                with open(ID_INDEX, "w") as f:
                    f.write("\n".join(sorted(indexed)))
            return
        try:
            if request["op"] == "save":
                if MODE == "solosave" and owner is None:
                    raise RuntimeError(REFUSED)
                ident = uuid.uuid4().hex
                if MODE == "early":
                    answer({"id": request["id"], "ok": True, "result": {"id": ident}})
                    time.sleep(0.2)
                    save(ident, request["text"])
                    continue
                if MODE == "vague":
                    save(ident, request["text"])
                    answer({"id": request["id"], "ok": True, "result": {"id": ident}})
                    time.sleep(0.2)
                    append(MEANING, f"{ident}|{time.time()}|{request['text']}\n".encode())
                    continue
                if MODE == "lazy":
                    with locked():
                        append(JOURNAL, f"{ident}|{time.time()}|{request['text']}\n".encode())
                    answer({"id": request["id"], "ok": True, "result": {"id": ident}})
                    time.sleep(0.2)
                    apply_journal()
                    continue
                save(ident, request["text"])
                indexed.add(ident)
                result = {"id": ident}
            elif request["op"] == "change":
                if MODE == "earlychange":
                    answer({"id": request["id"], "ok": True, "result": {"id": request["record"]}})
                    time.sleep(0.2)
                    change(request["record"], request["text"])
                    continue
                change(request["record"], request["text"])
                result = {"id": request["record"]}
            else:
                result = handle(request)
        except Exception as e:
            answer({"id": request["id"], "ok": False, "error": repr(e)})
        else:
            answer({"id": request["id"], "ok": True, "result": result})


main()
