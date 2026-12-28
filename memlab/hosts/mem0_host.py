"""Host process of Mem0 open source (JSON lines on stdio): mem0_host.py RUN_DIR.

Run by the Python of the Mem0 install with -I, so it imports nothing from memlab. Configuration and the
reasons for it: docs/adapters/mem0.md.
"""
import json
import os
import sys
from pathlib import Path

USER = "memlab"
MODEL = "BAAI/bge-small-en-v1.5"
DIMS = 384
LIST_ALL = 10_001  # get_all() returns 20 by default; one more than the harness limit of 10,000 facts

calls = []  # model calls attempted; with infer=False there must be none


def inside(run, name, path):
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(run):
        raise SystemExit(f"refusing to start: {name} {resolved} is outside the run folder {run}")
    print(f"path {name}: {resolved}", file=sys.stderr, flush=True)
    return str(resolved)


def note(run, filename, text):
    with open(run / filename, "a", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {text}\n")


def open_memory(run):
    mem0_dir = inside(run, "MEM0_DIR", os.environ["MEM0_DIR"])
    inside(run, "HOME", os.environ["HOME"])
    qdrant = inside(run, "vector store", run / "data" / "qdrant")
    history = inside(run, "history db", run / "data" / "history.db")

    def connections(event, args):  # every socket connect of any library, recorded
        if event == "socket.connect":
            note(run, "network.log", repr(args[1]))

    sys.addaudithook(connections)

    from mem0 import Memory
    from mem0.memory import setup, telemetry

    if telemetry.MEM0_TELEMETRY:
        raise SystemExit("refusing to start: Mem0 telemetry is on")
    inside(run, "mem0 directory in use", setup.mem0_dir)
    if setup.mem0_dir != os.environ["MEM0_DIR"] and Path(setup.mem0_dir).resolve() != Path(mem0_dir):
        raise SystemExit(f"refusing to start: Mem0 uses {setup.mem0_dir}")

    memory = Memory.from_config({
        "vector_store": {"provider": "qdrant", "config": {"path": qdrant, "embedding_model_dims": DIMS}},
        "embedder": {"provider": "fastembed", "config": {"model": MODEL, "embedding_dims": DIMS}},
        "history_db_path": history,
    })
    inside(run, "vector store in use", memory.config.vector_store.config.path)
    inside(run, "history db in use", memory.config.history_db_path)

    def no_model(*args, **kwargs):
        calls.append(1)
        note(run, "model_calls.log", "a model call was attempted")
        raise RuntimeError("a model call was attempted")

    memory.llm.generate_response = no_model
    return memory


def handle(memory, request):
    op = request["op"]
    mine = {"user_id": USER}
    if op == "save":
        answer = memory.add(request["text"], user_id=USER, infer=False)
        results = answer.get("results")
        if not (results and len(results) == 1 and results[0].get("event") == "ADD" and results[0].get("id")):
            raise ValueError(f"add() did not confirm: {answer!r}")
        return {"id": results[0]["id"], "answer": answer}
    if op == "change":
        answer = memory.update(request["record"], text=request["text"])
        return {"id": request["record"], "answer": answer}
    if op == "delete":
        answer = memory.delete(request["record"])
        return {"id": request["record"], "answer": answer}
    if op == "search":
        found = memory.search(request["query"], filters=mine, top_k=request["k"])
        return [row["memory"] for row in found["results"]]
    if op == "listing":
        rows = memory.get_all(filters=mine, top_k=LIST_ALL)["results"]
        if len(rows) >= LIST_ALL:
            raise ValueError("listing is full: the count would not be exact")
        return sum(request["token"] in row["memory"] for row in rows)
    if op == "settle":
        return "no-op"  # add, update and delete do all their work before they return
    raise ValueError(f"unknown operation {op}")


def main(run_dir):
    # Libraries may print; the protocol keeps the real stdout to itself.
    protocol = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    def send(message):
        protocol.write(json.dumps(message) + "\n")
        protocol.flush()

    memory = open_memory(Path(run_dir).resolve())
    send({"ready": True})
    for line in sys.stdin:
        request = json.loads(line)
        if request["op"] == "close":
            memory.close()  # the documented close; the Qdrant folder is released when the process ends
            return
        before = len(calls)
        try:
            result = handle(memory, request)
            if len(calls) != before:
                raise RuntimeError("a model call was attempted")
        except Exception as e:
            send({"id": request["id"], "ok": False, "error": repr(e)})
        else:
            send({"id": request["id"], "ok": True, "result": result})


if __name__ == "__main__":
    main(*sys.argv[1:])
