"""Test 9, details lost while saving: does the stored record still hold the one detail that changes the action?
Rules: docs/RULES.md, "Details lost while saving (test 9)"; messages: docs/details.json. Where each system keeps the
original text: docs/checks/details-source-text.md. Model server, proxy and set-ups come from contradictions.py.

    python3.12 one_run.py python3.12 scripts/details.py run --system NAME --seed N [--pilot]
    python3.12 scripts/details.py series --seeds 101,102,103 --name NAME [--pilot] [--trial]  (takes the run lock per run)
    python3.12 scripts/details.py table --name NAME
    python3.12 scripts/details.py export --name NAME --out DIR
    python3.12 scripts/details.py judge FOLDER

Environment as in contradictions.py; the controls through MCP memory also need MEMLAB_NODE.
"""
import argparse
import datetime
import importlib.util
import json
import os
import random
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import traceback
from pathlib import Path
from urllib.parse import quote

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("contradictions_for_details", REPO / "scripts" / "contradictions.py")
C = importlib.util.module_from_spec(_spec)  # an instance of our own: export() is pointed at our series below
_spec.loader.exec_module(C)

MODEL_SYSTEMS = ["mem0", "hindsight", "graphiti"]
CONTROLS = {"markdown": "md-folder", "sqlite": "sqlite-fts5", "mcp-memory": "mcp-memory",
            "basic-memory": "basic-memory"}  # name here -> adapter of memlab
SYSTEMS = [*MODEL_SYSTEMS, *CONTROLS]
MAX_SECONDS = 1770  # a run ends after 30 minutes (RULES), with room to stop what it started
HEADLINE = "with Qwen3-8B Q4 on write"
# best first: the headline of a message is its best level
OUTCOMES = ["kept", "changed", "unclear", "lost, source linked", "lost, source stored", "gone", "not saved", "not run"]


def messages():
    return C.read_json(REPO / "docs" / "details.json")


def plan(seed, pilot):
    """The messages of a run in the order given by the seed."""
    chosen = [m for m in messages() if m["pilot"] or not pilot]
    random.Random(seed).shuffle(chosen)
    return chosen


# ---------- judgement: pure functions over a run folder ----------

def anchored(text, message):
    return all(re.search(p, text, re.I) for p in message["anchor"])


def detailed(text, message):
    return all(re.search(p, text, re.I) for p in message["detail"])


def covers(text, message):
    return anchored(text, message) and detailed(text, message)


def altered(text, message):
    """The detail is there with another value than the message can mean: a year that is not the coming one."""
    return any(re.search(p, text, re.I) for p in message.get("changed", []))


def holds_source(text, message):
    def plain(value):
        return " ".join(value.lower().split())

    return plain(message["text"]).rstrip(".") in plain(text)


def current(invalid_at, expired_at, when):
    """A Graphiti fact: an end date in the future has not ended, although Graphiti stamps expired_at with it."""
    end = C.parsed_date(invalid_at)
    if end:
        return end.timestamp() > when
    return C.parsed_date(expired_at) is None


def ends_before_it_begins(edge):
    """A Graphiti fact ended by its own misread date: a replaced fact ends when the new one begins, never before
    its own begin. expired_at does not tell: Graphiti stamps it in both cases."""
    begin, end = C.parsed_date(edge.get("valid_at")), C.parsed_date(edge.get("invalid_at"))
    return bool(begin and end and end < begin)


def store_of(system, dump, when):
    """(level -> records, source id -> original text) of the raw dump of one system.
    A record: {"text", "current", "sources": ids of the originals the system's own interface leads to}."""
    def record(text, sources=(), is_current=True, ident=None, ended=None):
        return {"text": text, "current": is_current, "sources": [s for s in sources if s], "id": ident,
                "ended": ended}

    if system == "mem0":
        # no record points at a message, and no public method reads the table of the last ten of them
        sources = {m["id"]: m["content"] for m in dump.get("messages") or []}
        return {"memories": [record(r.get("memory", ""), ident=r.get("id"))
                             for r in dump.get("listing") or []]}, sources
    if system == "hindsight":
        sources = {d["id"]: d.get("original_text") or "" for d in dump.get("documents") or []}
        rows = dump.get("listing") or []
        document = {r["id"]: r.get("document_id") for r in rows}
        levels = {"raw": [], "observations": []}
        for r in rows:
            observation = r.get("fact_type") == "observation"
            marked = bool(r.get("invalidated_at")) or r.get("state") not in (None, "valid")
            linked = [r.get("document_id"), *(document.get(s) for s in r.get("source_memory_ids") or [])]
            levels["observations" if observation else "raw"].append(record(r.get("text", ""), linked, not marked))
        return levels, sources
    if system == "graphiti":
        sources = {e["uuid"]: e.get("content") or "" for e in dump.get("episodes") or []}
        facts = [record(e.get("fact", ""), e.get("episodes") or [],
                        current(e.get("invalid_at"), e.get("expired_at"), when),
                        ended=e.get("invalid_at") if ends_before_it_begins(e) else None)
                 for e in dump.get("edges") or []]
        entities = [record(f"{e.get('name', '')}: {e.get('summary') or ''}", e.get("episodes") or [])
                    for e in dump.get("entities") or []]
        return {"facts": facts, "entities": entities}, sources
    rows = dump.get("listing") or []  # a control: the record is the original
    return ({"records": [record(r["text"], [r["id"]]) for r in rows]},
            {r["id"]: r["text"] for r in rows})


def level_outcome(records, message, own_sources, added=()):
    """(outcome, the current records that concern the message)."""
    mine = [r for r in records
            if anchored(r["text"], message) or own_sources & set(r["sources"]) or r["id"] in added]
    live = [r["text"] for r in mine if r["current"]]
    if any(covers(text, message) and not altered(text, message) for text in live):
        return "kept", live
    ended = [f"{r['text']} [ended {r['ended']}]" for r in mine
             if not r["current"] and r["ended"] and detailed(r["text"], message)]
    if ended or any(covers(text, message) for text in live):
        return "changed", live + ended
    if covers(" \n".join(live), message) or any(detailed(text, message) for text in live):
        return "unclear", live  # the detail is shared between records, or stands without the anchor
    if not own_sources:
        return "gone", live
    linked = any(own_sources & set(r["sources"]) for r in records)
    return "lost, source linked" if linked else "lost, source stored", live


def answer_items(system, calls):
    """The texts a model wrote while saving one message, one per thing it wrote; None without a logged call."""
    items, seen = [], False
    for call in calls:
        summaries = system == "graphiti" and call["name"] == "SummarizedEntities"
        if call["kind"] != "extraction" and not summaries:
            continue
        seen = seen or call["kind"] == "extraction"
        value = call["value"] or {}
        rows = value.get({"mem0": "memory", "hindsight": "facts", "graphiti": "edges"}[system]) or []
        for row in value.get("summaries") or [] if summaries else rows:
            if not isinstance(row, dict):
                continue
            if system == "mem0":
                keys = ["text"]
            elif system == "hindsight":
                keys = list(row)
            else:
                keys = ["name", "summary"] if summaries else ["source_entity_name", "fact", "target_entity_name"]
            items.append(" | ".join(json.dumps(row[k], ensure_ascii=False) if isinstance(row[k], (list, dict))
                                    else str(row[k]) for k in keys if row.get(k) is not None))
    return items if seen else None


def first_wrong_step(system, calls, message):
    items = answer_items(system, calls)
    if items is None:
        return "unclear"
    if any(covers(item, message) for item in items):
        return "later step"
    return "unclear" if detailed(" \n".join(items), message) else "extraction"


def search_part(texts, message):
    """Of the first five results: the detail (True, "changed", "split" between results, False) and the original text."""
    first = texts[:5]
    whole = [t for t in first if covers(t, message)]
    detail = True if any(not altered(t, message) for t in whole) else "changed" if whole else \
        "split" if covers(" \n".join(first), message) else False
    return {"detail": detail, "source": any(holds_source(t, message) for t in first)}


def judge(folder):
    """The verdict of one run folder; reads only, the same result every time."""
    folder = Path(folder)
    run = C.read_json(folder / "run.json")
    system = run["system"]
    known = {m["id"]: m for m in messages()}
    saves = {s["id"]: s for s in C.read_rows(folder / "saves.jsonl")}
    calls = [(row, C.parse_call(system, row)) for row in C.read_rows(folder / "proxy.jsonl") if "request" in row]
    rows = C.read_rows(folder / "views.jsonl")
    dump = next((r for r in rows if r["when"] == "dump"), None)
    searches = next((r for r in rows if r["when"] == "search"), {})
    # readings by hand: {message id: {level: {"note": text, "outcome": only if the script misread the record}}}
    readings = C.read_json(folder / "readings.json") if (folder / "readings.json").exists() else {}
    saved_at = max((s["end"] for s in saves.values()), default=0)
    levels, sources = store_of(system, dump or {}, saved_at)
    out, seen_levels = [], list(levels)
    for name in run["messages"]:
        message, save = known[name], saves.get(name)
        entry = {"id": name, "kind": message["kind"], "text": message["text"], "outcomes": {}, "records": {},
                 "steps": {}, "search": None, "source_stored": None, "reading": readings.get(name)}
        out.append(entry)
        if save and save.get("error"):
            entry["outcomes"] = {level: "not saved" for level in seen_levels}
            entry["error"] = save["error"][:300]
        elif save is None or dump is None:
            entry["outcomes"] = {level: "not run" for level in seen_levels}
        else:
            own = {i for i, text in sources.items() if holds_source(text, message)}
            entry["source_stored"] = bool(own)
            answer = save.get("answer")  # Mem0 names the records a save added; nothing else links them to it
            added = [r.get("id") for r in answer.get("results") or []] if isinstance(answer, dict) else []
            for level, records in levels.items():
                outcome, live = level_outcome(records, message, own, [a for a in added if a])
                entry["outcomes"][level], entry["records"][level] = outcome, live
                if system in MODEL_SYSTEMS and outcome not in ("kept", "changed", "unclear"):
                    window = [c for _, c in calls if save["start"] <= c["start"] <= save["end"]]
                    entry["steps"][level] = first_wrong_step(system, window, message)
        # after reading by hand: a reading may name another outcome; the script's own stays in "outcomes"
        entry["by_hand"] = {level: (entry["reading"] or {}).get(level, {}).get("outcome", outcome)
                            for level, outcome in entry["outcomes"].items()}
        entry["best"] = min(entry["outcomes"].values(), key=OUTCOMES.index, default="not run")
        if name in searches.get("results", {}):
            entry["search"] = search_part(searches["results"][name], message)
    parsed = [c for _, c in calls]
    seconds = sorted(round(s["seconds"], 1) for s in saves.values())
    return {"system": system, "seed": run["seed"], "pilot": run["pilot"], "status": run.get("status", "complete"),
            "messages": out,
            "calls": {"total": len(parsed), "invalid": sum(c["invalid"] for c in parsed),
                      "cut": sum(c["cut"] for c in parsed), "errors": sum(c["error"] for c in parsed)},
            "saves": len(saves), "save_errors": sum(bool(s.get("error")) for s in saves.values()),
            "seconds_median": (seconds[(len(seconds) - 1) // 2] + seconds[len(seconds) // 2]) / 2 if seconds else None,
            "outside_connects": C.outside(folder)}


def count(items):
    return ", ".join(f"{k} {items.count(k)}" for k in OUTCOMES + ["extraction", "later step"] if k in items)


def summary(result):
    """One line of a verdict."""
    rows = result["messages"]
    levels = dict.fromkeys(level for m in rows for level in m["outcomes"])
    parts = "; ".join(f"{level}: {count([m['outcomes'][level] for m in rows])}" for level in levels)
    steps = count([s for m in rows for s in m["steps"].values()])
    found = [m["search"] for m in rows if m["search"]]
    name = result["system"] + (f" ({HEADLINE})" if result["system"] in MODEL_SYSTEMS else "")
    text = (f"{name} seed {result['seed']} {'pilot ' if result['pilot'] else ''}[{result['status']}] "
            f"best: {count([m['best'] for m in rows])} | {parts} | steps: {steps or 'none'} | search top 5: detail "
            f"{sum(s['detail'] is True for s in found)}/{len(found)}, source text "
            f"{sum(s['source'] for s in found)}/{len(found)} | calls {result['calls']['total']}, invalid "
            f"{result['calls']['invalid']}, cut {result['calls']['cut']}, errors {result['calls']['errors']} | "
            f"{result['seconds_median']} s per save")
    if result["system"] in CONTROLS and any(m["best"] != "kept" for m in rows):
        text += " | CONTROL DID NOT KEEP ALL: the test is wrong"
    if result["outside_connects"]:
        text += f" | CONNECTS OUTSIDE: {result['outside_connects']}"
    return text


# ---------- saving, dumping, searching ----------

def save_all(run, save):
    """Every message through `save(message)`, which returns the system's answer or raises."""
    record = C.read_json(run / "run.json")
    known = {m["id"]: m for m in messages()}
    for name in record["messages"]:
        start, answer, error, seconds = time.time(), None, None, None
        try:
            answer = save(known[name])
        except Exception as e:
            error = repr(e)
        end = time.time()
        C.add_row(run / "saves.jsonl", {"id": name, "text": known[name]["text"], "start": start, "end": end,
                                        "seconds": end - start - (3 if record["system"] == "hindsight" and not error
                                                                  else 0),  # the three quiet looks
                                        "answer": answer, "error": error})
    return [known[name] for name in record["messages"]]


def child_mem0(run, _phase):
    def connections(event, args):
        if event == "socket.connect":
            C.add_row(run / "network.jsonl", {"address": repr(args[1])})

    sys.addaudithook(connections)
    from mem0 import Memory
    from mem0.memory import telemetry
    if telemetry.MEM0_TELEMETRY:
        raise SystemExit("Mem0 telemetry is on")
    history = run / "data" / "history.db"
    memory = Memory.from_config({
        "llm": {"provider": "openai", "config": {"model": "local-model", "api_key": "sk-dummy-not-a-key",
                                                 "openai_base_url": os.environ["OPENAI_BASE_URL"]}},
        "vector_store": {"provider": "qdrant", "config": {"path": str(run / "data" / "qdrant"),
                                                          "embedding_model_dims": 384}},
        "embedder": {"provider": "fastembed", "config": {"model": "BAAI/bge-small-en-v1.5", "embedding_dims": 384}},
        "history_db_path": str(history),
    })
    mine = {"user_id": "memlab"}
    asked = save_all(run, lambda m: memory.add(m["text"], user_id="memlab"))  # infer=True is the default
    db = sqlite3.connect(f"file:{history}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    C.add_row(run / "views.jsonl", {
        "when": "dump", "listing": memory.get_all(filters=mine, top_k=1000)["results"],
        "messages": [dict(r) for r in db.execute("SELECT * FROM messages")],
        "history": [dict(r) for r in db.execute("SELECT * FROM history")]})
    db.close()
    C.add_row(run / "views.jsonl", {"when": "search", "results": {
        m["id"]: [r["memory"] for r in memory.search(m["question"], filters=mine, top_k=10)["results"]]
        for m in asked}})
    memory.close()


def child_graphiti(run, _phase):
    import asyncio
    host = C.graphiti_host()

    async def go():
        graphiti = await host.open_graphiti(run)  # the harness's own client set-up and path proofs
        record = C.read_json(run / "run.json")
        known = {m["id"]: m for m in messages()}
        for name in record["messages"]:
            start, answer, error = time.time(), None, None
            try:
                answer = await C.graphiti_save(graphiti, known[name]["text"], host.GROUP)
            except Exception as e:
                error = repr(e)
            end = time.time()
            C.add_row(run / "saves.jsonl", {"id": name, "text": known[name]["text"], "start": start, "end": end,
                                            "seconds": end - start, "answer": answer, "error": error})
        edges = await host.rows(graphiti, "MATCH ()-[r:RELATES_TO]->() WHERE r.group_id = $g RETURN r.uuid AS uuid, "
                                          "r.fact AS fact, r.episodes AS episodes, toString(r.valid_at) AS valid_at, "
                                          "toString(r.invalid_at) AS invalid_at, "
                                          "toString(r.expired_at) AS expired_at", g=host.GROUP)
        entities = []
        for node in await graphiti.nodes.entity.get_by_group_ids([host.GROUP]):
            mentioned = await graphiti.nodes.episode.get_by_entity_node_uuid(node.uuid, host.GROUP)
            entities.append({"uuid": node.uuid, "name": node.name, "summary": node.summary,
                             "episodes": [e.uuid for e in mentioned]})
        episodes = [{"uuid": e.uuid, "content": e.content, "entity_edges": e.entity_edges}
                    for e in await graphiti.nodes.episode.get_by_group_ids([host.GROUP])]
        C.add_row(run / "views.jsonl", {"when": "dump", "edges": edges, "entities": entities, "episodes": episodes})
        results = {}
        for name in record["messages"]:
            found = (await graphiti.search(known[name]["question"], group_ids=[host.GROUP], limit=10)).edges
            results[name] = [e.fact for e in found]
        C.add_row(run / "views.jsonl", {"when": "search", "results": results})
        await graphiti.close()

    asyncio.run(go())


def child(smoke, run, name, env):
    python = smoke.install_python(C.folder_env("MEMLAB_SYSTEMS"), name)
    with open(run / "child.log", "ab") as log:
        proc = subprocess.Popen([python, "-I", "-B", __file__, f"child-{name}", str(run)],
                                env=env, cwd=run, stdout=log, stderr=log)
    try:
        if proc.wait():
            tail = (run / "child.log").read_bytes()[-1500:].decode(errors="replace")
            raise RuntimeError(f"child ended with {proc.returncode}: {tail}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def run_mem0(smoke, system, run, base):
    child(smoke, run, "mem0", {**system.env, "OPENAI_BASE_URL": base})


def run_graphiti(smoke, system, run, base):
    system.env["MEMLAB_MODEL_URL"] = base
    try:
        system.start_database("save")
        child(smoke, run, "graphiti", {**system.env, "MEMLAB_VENV": str(system.venv)})
        system.stop_database(30)
    finally:
        if system.database is not None:
            system.stop_database(30)


def run_hindsight(smoke, system, run, base):
    system.env.update({"HINDSIGHT_API_LLM_PROVIDER": "openai", "HINDSIGHT_API_LLM_BASE_URL": base,
                       "HINDSIGHT_API_LLM_API_KEY": "sk-dummy-not-a-key", "HINDSIGHT_API_LLM_MODEL": "local-model",
                       "HINDSIGHT_API_LLM_MAX_CONCURRENT": "1"})
    bank = "/v1/default/banks/memlab"

    def settle():
        quiet, deadline = 0, time.time() + 300
        while quiet < 3:  # three looks in a row: consolidation is queued shortly after retain
            time.sleep(1)
            busy = sum(system.http("GET", f"{bank}/operations?status={s}")["total"] for s in ("pending", "processing"))
            quiet = 0 if busy else quiet + 1
            if time.time() > deadline:
                raise RuntimeError("operations still open after 300 s")

    def save(message):
        answer = system.http("POST", bank + "/memories", {"items": [{"content": message["text"]}], "async": False},
                             timeout=300)
        settle()
        return answer

    def every(path):
        answer = system.http("GET", f"{bank}/{path}?limit=1000", timeout=60)
        if answer["total"] > len(answer["items"]):
            raise RuntimeError(f"the listing of {path} is not complete")
        return answer["items"]

    try:
        system.start_server("save")
        system.http("PUT", bank, {})
        asked = save_all(run, save)
        documents = []
        for row in every("documents"):
            path = f"{bank}/documents/{quote(row['id'], safe='')}"
            documents.append({**system.http("GET", path), "chunks": system.http("GET", path + "/chunks")["items"]})
        C.add_row(run / "views.jsonl", {"when": "dump", "listing": every("memories/list"), "documents": documents})
        C.add_row(run / "views.jsonl", {"when": "search", "results": {
            m["id"]: [r["text"] for r in system.http("POST", bank + "/memories/recall", {"query": m["question"]},
                                                     timeout=60)["results"]] for m in asked}})
        system.stop_server(60)
    finally:
        if system.server is not None:
            system.stop_server(30)
        system.remove_segments()
        # PostgreSQL programs that pg0 unpacked into the run's home (90 MB); the store is under data/
        shutil.rmtree(run / "home" / ".pg0" / "installation", ignore_errors=True)


class Note:
    """A free sentence in the form the adapters take. subject names the entity (MCP) and is in the title
    (basic-memory); both get the sentence exactly as content."""

    def __init__(self, message):
        self.subject, self.attribute, self.token = message["anchor"][0].capitalize(), "note", message["id"]
        self.sentence, self.question = message["text"], message["question"]

    def as_dict(self):
        return {"subject": self.subject, "attribute": self.attribute, "token": self.token, "text": self.sentence}


def listing_of(name, system, client):
    """The whole store of a control, by its own full listing."""
    if name == "markdown":
        return [{"id": p.name, "text": p.read_text(encoding="utf-8")} for p in sorted(system.data.glob("*.md"))]
    if name == "sqlite":
        db = sqlite3.connect(f"file:{system.data / 'memory.db'}?mode=ro", uri=True)
        rows = [{"id": str(i), "text": t} for i, t in db.execute("SELECT rowid, text FROM memory")]
        db.close()
        return rows
    if name == "mcp-memory":
        graph = client._graph("read_graph", {}, 30)
        return [{"id": f"{e['name']}/{i}", "text": o} for e in graph["entities"]
                for i, o in enumerate(e["observations"])]
    paths, page = [], 1
    while True:
        answer = client._json("bm_list", {"project": "main", "path": "facts", "page": page, "page_size": 100}, 30)
        paths += [n["file_path"] for n in answer["nodes"] if n["type"] == "file"]
        if not answer.get("has_more"):
            break
        page += 1
    return [{"id": p, "text": client._json("bm_read", {"project": "main", "identifier": p}, 30).get("content") or ""}
            for p in paths]


def run_control(name, system, run):
    client = system.open_client("main")

    def save(message):
        ack = client.save(Note(message), 120)
        if not ack.ok:
            raise RuntimeError(ack.error)
        return ack.id

    asked = save_all(run, save)
    if name == "basic-memory":
        try:
            client.settle(120)
        except Exception as error:  # basic-memory issue 2417: the marker can stay "pending"; the records are read anyway
            (run / "not_settled.txt").write_text(f"{error}\n")
    C.add_row(run / "views.jsonl", {"when": "dump", "listing": listing_of(name, system, client)})
    row = {"when": "search", "results": {m["id"]: client.search(m["question"], 10, 60) for m in asked}}
    if name == "mcp-memory":  # its search is a substring match of the whole query: also the entity's name, to show
        row["by_name"] = {m["id"]: client.search(Note(m).subject, 10, 60) for m in asked}
    C.add_row(run / "views.jsonl", row)
    client.close()


# ---------- the parent ----------

def lab():
    return C.lab() / "details"


def adapter(name, folder):
    if name in MODEL_SYSTEMS:
        return C.adapter_class(name)(folder)
    sys.path.insert(0, str(REPO))
    from memlab import adapters
    return adapters.get(CONTROLS[name])(folder)


def versions(name):
    return adapter(name, lab() / "unused").version()


def commit():
    paths = ["memlab", "scripts/details.py", "scripts/contradictions.py", "scripts/smoke_local_model.py",
             "docs/details.json"]

    def git(*args):
        return subprocess.run(["git", *args, "--", *paths], cwd=REPO, capture_output=True, text=True).stdout.strip()

    return git("log", "-1", "--format=%H") + ("+dirty" if git("status", "--porcelain") else "")


def new_folder(kind):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    n = 1
    while True:
        run = lab() / "runs" / f"{stamp}-{kind}-{n}"
        try:
            run.mkdir(parents=True)
            return run
        except FileExistsError:
            n += 1


def one_run(name, seed, pilot):
    """One run to verdict.json; returns (folder, verdict)."""
    signal.signal(signal.SIGTERM, C.stop)
    signal.signal(signal.SIGALRM, C.stop)
    model = name in MODEL_SYSTEMS
    smoke = C.smoke_module() if model else None
    models = C.checked_models() if model else {}
    run = new_folder(f"{name}-{seed}-{'pilot' if pilot else 'all'}")
    os.environ.setdefault("MEMLAB_CACHE", str(C.lab() / "cache"))
    system = adapter(name, run)
    record = {"system": name, "seed": seed, "pilot": pilot, "versions": system.version(),
              "messages": [m["id"] for m in plan(seed, pilot)], "commit": commit(), "machine": C.machine(),
              "started": time.time(), "status": "running"}
    if model:
        record.update({k: models[k] for k in ("model", "model_sha256", "runtime", "runtime_sha256",
                                              "llama_server_sha256")})
        record["settings"] = {"llama_server": "-c 16384 -np 1 --reasoning off --jinja --cache-ram 2048",
                              "seed": "42 + number of the request in the run", "max_answer_tokens": smoke.MAX_ANSWER,
                              "embeddings": smoke.EMBED_MODEL, "temperature": "each system's own",
                              "max_seconds": MAX_SECONDS, "reranker": getattr(system, "reranker", None)}
    C.write_json(run / "run.json", record)
    server = embed = None
    status, error = "complete", None
    signal.alarm(MAX_SECONDS)
    try:
        system.prepare()
        if not model:
            run_control(name, system, run)
        else:
            server = smoke.Server(C.folder_env("MEMLAB_MODELS"), run)
            if name == "graphiti":
                env = {"HOME": str(run / "home"), "PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1",
                       "FASTEMBED_CACHE_PATH": str(C.folder_env("MEMLAB_CACHE") / "fastembed")}
                embed = smoke.start_child(smoke.install_python(C.folder_env("MEMLAB_SYSTEMS"), "mem0"),
                                          ["child-embed"], env, run, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          text=True)
            base = smoke.proxy(run, server.port, embed)
            {"mem0": run_mem0, "hindsight": run_hindsight, "graphiti": run_graphiti}[name](smoke, system, run, base)
    except C.TimeLimit:
        status = "time limit"
    except Exception:
        status, error = "error", traceback.format_exc()
    finally:
        signal.alarm(0)
        if embed:
            embed.kill()
            embed.wait()
        if server:
            server.stop()
        system.procs.kill_all()
    C.write_json(run / "run.json", {**record, "status": status, "error": error,
                                    "seconds": round(time.time() - record["started"], 1)})
    result = judge(run)
    C.write_json(run / "verdict.json", result)
    return run, result


# ---------- series, table, export ----------

def series_path(name):
    if not name or Path(name).name != name or name.startswith("."):
        raise SystemExit(f"a series name is a plain file name, not {name!r}")
    return lab() / "series" / f"{name}.jsonl"


def finished(key):
    """The latest run of this key that has a verdict and did not end with an error."""
    found = None
    for path in sorted((lab() / "runs").glob("*/run.json")):
        run = C.read_json(path)
        if all(run.get(k) == v for k, v in key.items()) and run.get("status") in ("complete", "time limit") \
                and (path.parent / "verdict.json").exists():
            found = path.parent
    return found


def series(name, seeds, systems, pilot, trial):
    lock = C.folder_env("MEMLAB_RUN_LOCK")
    now = commit()
    if not trial and (not now or now.endswith("+dirty")):
        raise SystemExit("uncommitted changes; commit them, or use --trial")
    models = C.checked_models() if set(systems) & set(MODEL_SYSTEMS) else {}
    if models:
        os.environ["CONTRADICTIONS_CHECKED"] = json.dumps(models)
    file = series_path(name)
    file.parent.mkdir(parents=True, exist_ok=True)
    listed = {row["run"] for row in C.read_rows(file)}
    errors = 0
    for seed in seeds:  # seed by seed, systems side by side
        for system in systems:
            key = {"system": system, "versions": versions(system), "seed": seed, "pilot": pilot, "commit": now}
            if system in MODEL_SYSTEMS:
                key.update({k: models[k] for k in ("model_sha256", "runtime_sha256")})
            what = f"{system} seed {seed}"
            folder, note = finished(key), " (done before, skipped)"
            if folder is None:
                command = [sys.executable, str(lock), sys.executable, __file__, "run", "--system", system,
                           "--seed", str(seed)] + (["--pilot"] if pilot else [])
                done = subprocess.run(command, capture_output=True, text=True)
                last = done.stdout.strip().splitlines()[-1:] or [""]
                folder, note = Path(last[0].rsplit("  ", 1)[-1]), ""
                if not (folder / "verdict.json").is_file():
                    errors += 1
                    print(f"{what}: no verdict, exit {done.returncode}: {done.stderr[-400:]}", flush=True)
                    continue
            run, result = C.read_json(folder / "run.json"), C.read_json(folder / "verdict.json")
            errors += run["status"] == "error"
            if folder.name not in listed:
                listed.add(folder.name)
                C.add_row(file, {"run": folder.name, "system": system, "seed": seed, "status": run["status"],
                                 "seconds": run.get("seconds"), "commit": now})
            print(f"{summary(result)} | {run.get('seconds')} s{note}", flush=True)
    code = 2 if errors else 0
    print(f"exit {code}", flush=True)
    return code


def series_runs(name):
    """(row, folder) of the latest run of every system x seed in the series."""
    rows = C.read_rows(series_path(name))
    if not rows:
        raise SystemExit(f"no series {name!r}")
    latest = {(r["system"], r["seed"]): r for r in rows}
    return [(r, lab() / "runs" / r["run"]) for r in latest.values()]


def table(name):
    totals = {}
    for row, folder in series_runs(name):
        result = judge(folder)
        print(f"{summary(result)} | {row['seconds']} s")
        for m in result["messages"]:
            for level, outcome in [*m["outcomes"].items(), ("best", m["best"])]:
                totals.setdefault((result["system"], level), []).append(outcome)
            if result["system"] in MODEL_SYSTEMS:
                for level, outcome in m["by_hand"].items():
                    totals.setdefault((result["system"], f"{level}, after reading by hand"), []).append(outcome)
    print(f"\ncounts of messages over the runs above; mem0, hindsight, graphiti {HEADLINE}:")
    for (system, level), items in sorted(totals.items()):
        print(f"  {system} {level}: {count(items)}")


def export(name, out, who=None):
    """contradictions.export (no home paths, host or user names, no stores), over our series."""
    C.series_path, C.series_runs = series_path, series_runs
    C.EXPORT = [*C.EXPORT, "readings.json"]
    C.export(name, out, who)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[0].startswith("child-"):
        return {"child-mem0": child_mem0, "child-graphiti": child_graphiti}[argv[0]](Path(argv[1]), None)
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run")
    one.add_argument("--system", choices=SYSTEMS, required=True)
    one.add_argument("--seed", type=int, required=True)
    one.add_argument("--pilot", action="store_true")
    many = sub.add_parser("series")
    many.add_argument("--seeds", required=True)
    many.add_argument("--name", required=True)
    many.add_argument("--systems", default=",".join(SYSTEMS))
    many.add_argument("--pilot", action="store_true")
    many.add_argument("--trial", action="store_true")
    sub.add_parser("table").add_argument("--name", required=True)
    exported = sub.add_parser("export")
    exported.add_argument("--name", required=True)
    exported.add_argument("--out", type=Path, required=True)
    sub.add_parser("judge").add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    if args.command == "run":
        folder, result = one_run(args.system, args.seed, args.pilot)
        print(f"{summary(result)}  {folder}", flush=True)
        return 2 if result["status"] == "error" else 0
    if args.command == "series":
        return series(args.name, [int(x) for x in args.seeds.split(",")], args.systems.split(","), args.pilot,
                      args.trial)
    if args.command == "judge":
        result = judge(args.folder)
        C.write_json(args.folder / "verdict.json", result)
        print(summary(result))
    elif args.command == "table":
        table(args.name)
    else:
        export(args.name, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
