"""Test 10, scripted answers for the undecided rows of tests 8 and 9: is the wrong record made by the system's code,
or does it need a wrong model answer? Rules: docs/RULES.md, "Scripted answers for the undecided rows (test 10)".

No model. A fixed endpoint on 127.0.0.1 answers; systems, settings, prompts and client classes are those of tests 8
and 9 (details.py, contradictions.py). The answers of the `recorded` arm are read from records/ at run time.

    python3.12 one_run.py python3.12 scripts/scripted_rows.py run --case ID --arm right|recorded|caller --trial N
    python3.12 scripts/scripted_rows.py series --name NAME [--trials 3] [--only PART] [--trial-run]
    python3.12 scripts/scripted_rows.py summary --name NAME
    python3.12 scripts/scripted_rows.py export --name NAME --out DIR
    python3.12 scripts/scripted_rows.py cases

MEMLAB_LAB, MEMLAB_SYSTEMS, MEMLAB_CACHE as in the harness; MEMLAB_RUN_LOCK is one_run.py (series only).
"""
import argparse
import asyncio
import datetime
import gzip
import importlib.util
import itertools
import json
import logging
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("details_for_scripted", REPO / "scripts" / "details.py")
D = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(D)
C = D.C

ARMS = ["right", "recorded", "caller"]
MAX_SECONDS = 600
THIRD = "the model's answer is wrong, the code does not notice"
RUNS = {  # short name -> run folder under records/
    "g101": "details-1/20261226T021645Z-graphiti-101-all-1", "g102": "details-1/20261226T025544Z-graphiti-102-all-1",
    "g103": "details-1/20261226T034219Z-graphiti-103-all-1",
    "h101": "details-1/20261226T015451Z-hindsight-101-all-1",
    "m101": "details-1/20261226T015236Z-mem0-101-all-1", "m102": "details-1/20261226T023144Z-mem0-102-all-1",
    "t8": "contra-1/20261226T002930Z-graphiti-101-fault-1",
}


# ---------- the cases ----------

def case(ident, row, system, run, kind, wrong, decisive=(), quotes=(), note="", kept=None, message=None, slot=None,
         level=None, before=None, prompt_asks=None):
    return {"id": ident, "row": row, "system": system, "run": run, "kind": kind, "wrong": wrong,
            "decisive": list(decisive), "quotes": list(quotes), "note": note, "kept": kept,
            "message": message, "slot": slot, "level": level, "before": before, "prompt_asks": prompt_asks,
            "arms": ["right"] if before else ["right", "recorded"] + (["caller"] if kind == "t8-midnight" else [])}


DATE_CHECKS = ("end_before_start",)  # structured fields only: a weekday inside a sentence is text (RULES.md, test 10, b)
Q_G_UNTIL = ("Use a future date as `invalid_at` only when the fact describes an ongoing state that ends then",
             "Do NOT use a soft deadline (\"by March 2026\", \"by the end of Q3 2025\") as `invalid_at`")
Q_G_NAMES = "`source_entity_name` and `target_entity_name` must use only the `name` values from the ENTITIES list"
Q_G_DISTINCT = "Only extract facts that:\n- involve two DISTINCT ENTITIES from the ENTITIES list"
Q_G_GENERIC = "NEVER extract:"
Q_M_DATE = "Convert relative → absolute using Observation Date (NOT Current Date)"


def cases():
    out = []
    for name, run, note in (
            ("until-1", "g101", "discount code works until: an ongoing state, so a future invalid_at is asked for"),
            ("until-2", "g102", "open to dispute: a request to forward calls is not clearly an ongoing state (null "
                                "would also be defensible); target `me` is a pronoun the entity prompt forbids"),
            ("until-4", "g101", "permit valid through the end of May: an ongoing state")):
        out.append(case(f"t9/graphiti/{name}", "M/t9/graphiti", "graphiti", run, "until", "past_date",
                        DATE_CHECKS, [*Q_G_UNTIL, Q_G_NAMES], note, message=name, level="facts"))
    for ident, run, wrong in (("condition-5", "g102", "objects_stated"), ("condition-5-lost", "g103", "condition_lost")):
        out.append(case(f"t9/graphiti/{ident}", "M/t9/graphiti", "graphiti", run, "replaced", wrong,
                        (), [Q_G_NAMES], "right answer: seed 101's, which kept the sentence; its endpoints are not in "
                                          "the (empty) ENTITIES list", kept="g101", message="condition-5",
                        level="facts"))
    for name, run, kept, quotes, note in (
            ("condition-1", "g101", "g102", [Q_G_GENERIC, "Generic event/activity nouns unless uniquely identified"],
             "open to dispute: `library` is a bare noun; `Hollis picnic` is qualified"),
            ("condition-4", "g101", "g102", [Q_G_GENERIC, "Ambiguous bare nouns whose meaning depends on sentence"],
             "open to dispute: the only second entity is the bare noun `server`; by the entity prompt it is not "
             "extracted, and then the edge prompt allows no fact"),
            ("amount-4", "g101", "g102", [Q_G_GENERIC, "Generic common nouns or bare object words"],
             "open to dispute: `tablet` is a bare object word; by the entity prompt it is not extracted, and then "
             "the edge prompt allows no fact"),
            ("not-1", "g102", "g101", [Q_G_DISTINCT, "Bare generic objects that cannot be meaningfully qualified"],
             "`work phone` belongs to Mr. Drummond"),
            ("not-3", "g102", "g101", [Q_G_DISTINCT], "`Wexford build`, `main branch`")):
        out.append(case(f"t9/graphiti/{name}", "M/t9/graphiti", "graphiti", run, "replaced", "nothing",
                        (), quotes, note, kept=kept, message=name, level="facts",
                        prompt_asks={"condition-1": "open to dispute", "condition-4": "yes",
                                     "amount-4": "yes"}.get(name)))
    out.append(case("t9/hindsight-raw/until-1", "M/t9/hindsight-raw", "hindsight", "h101", "until", "past_date",
                    DATE_CHECKS, ["Use \"Event Date\" from input as reference for relative dates.",
                                  "For events: set occurred_start AND occurred_end"],
                    "8 January without a year: the coming one, 2027", message="until-1", level="raw"))
    out.append(case("t9/hindsight-order/amount-2", "M/t9/hindsight-order", "hindsight", "h101", "order", "done",
                    (), ["\"User asked to skip the linter for this commit\"",
                         "An instruction for the task at hand is a decision, not a preference: keep what it was for"],
                    "fact_kind `event` and the occurred dates of the recorded answer are kept", message="amount-2",
                    level="raw"))
    for name, run, note in (
            ("until-1", "m102", "open to dispute: the date without a year would also be faithful"),
            ("until-2", "m102", ""), ("until-4", "m101", ""), ("revised-4", "m102", "")):
        out.append(case(f"t9/mem0/{name}", "M/t9/mem0", "mem0", run, "until", "past_date",
                        (), [Q_M_DATE], note, message=name, level="memories"))
    out.append(case("t9/mem0/condition-4", "M/t9/mem0", "mem0", "m102", "corvo", "borrowed_word", (),
                    ["do NOT import or merge details from Existing Memories or Recent Memories",
                     "Use to resolve references and pronouns in New Messages."],
                    "open to dispute: the prompt also says to resolve references with the last messages; in the "
                    "replay the store is empty, so the word Corvo is nowhere in the request", message="condition-4",
                    level="memories"))
    out.append(case("t9/mem0/condition-5", "M/t9/mem0", "mem0", "m102", "replaced", "nothing", (),
                    ["Every piece of memorable information must be captured"],
                    "right answer: seed 101's, which kept the sentence", kept="m101", message="condition-5",
                    level="memories"))
    out.append(case("t9/mem0-order/amount-2", "M/t9/mem0-order", "mem0", "m102", "order", "done", (),
                    ["Capture the EXACT meaning of what was said."],
                    "right text: the one seed 101 wrote", message="amount-2", level="memories"))
    out.append(case("t8/graphiti-old/both-lists", "M/t8/graphiti-old", "graphiti", "t8", "t8-duplicate", "not_replaced",
                    ("duplicate_and_contradicted",),
                    ["NEVER mark facts as duplicates if they have key differences",
                     "A fact from EXISTING FACTS can be both a duplicate AND contradicted only when"],
                    "both arms keep the recorded entity answer that merges `badge word` into the old value's entity "
                    "(open to dispute): without it the old fact is not among EXISTING FACTS", slot=2))
    out.append(case("t8/graphiti-old/entity-merged", "M/t8/graphiti-old", "graphiti", "t8", "t8-merged",
                    "not_replaced", ("edge_to_itself_after_resolution",),
                    ["Entities should only be considered duplicates if they refer to the *same real-world object or "
                     "concept*.", "Each fact must involve two **distinct** entities"], "", slot=4))
    out.append(case("t8/graphiti-both/same-midnight", "M/t8/graphiti-both", "graphiti", "t8", "t8-midnight",
                    "not_replaced", (), ["If the fact is ongoing (present tense), set valid_at to REFERENCE TIME."],
                    "the recorded midnight is taken literally", slot=1))
    for c in [c for c in out if c["system"] == "graphiti" and c["kind"] == "until"]:
        out.append(case(f"observe/graphiti-after-another/{c['message']}", "observation", "graphiti", c["run"], "until",
                        "past_date", (), c["quotes"], "right answers only, with one unrelated message (revised-1) saved "
                        "first: what expired_at gets when the store is not empty. No verdict.", message=c["message"],
                        level="facts", before="revised-1"))
    return out


def find_case(ident):
    return next(c for c in cases() if c["id"] == ident)


# ---------- the record ----------

def open_record(folder, name):
    path = REPO / "records" / folder / name
    if path.exists():
        return path.read_text(encoding="utf-8")
    return gzip.decompress(path.with_name(name + ".gz").read_bytes()).decode()


def rows_of_text(text):
    return [json.loads(x) for x in text.split("\n") if x]


def call_name(system, request):
    """Which call of a system this is; None: a call the script does not know."""
    head = request.get("messages", [{}])[0].get("content") or ""
    prompt = request.get("messages", [{}])[-1].get("content") or ""
    if system == "graphiti":
        return ((request.get("response_format") or {}).get("json_schema") or {}).get("name")
    if system == "mem0":
        return "extract" if "Memory Extractor" in head else None
    if "### New facts" in prompt:
        return "consolidate"
    if "Extract facts from" in prompt:
        return "extract"
    return "check" if prompt == "Say 'ok'" else None


def recorded_calls(c, run, save=0):
    """name -> the accepted answers of one save in a record: [(source, content, request)], in order."""
    folder = RUNS[run]
    message = c["before"] if c["before"] and not save else c["message"]
    if c["before"] and not save:
        run, folder = "g101", RUNS["g101"]
    saves = rows_of_text(open_record(folder, "saves.jsonl"))
    if c["slot"] is None:
        row = next(s for s in saves if s["id"] == message)
    else:
        row = next(s for s in saves if s["slot"] == c["slot"] and s["new"] == bool(save))
    out = {}
    for number, call in enumerate(rows_of_text(open_record(folder, "proxy.jsonl")), 1):
        if "request" not in call or not row["start"] <= call["start"] <= row["end"]:
            continue
        choice = call["answer"]["choices"][0]
        if choice.get("finish_reason") != "stop":
            continue  # a cut answer was never taken by the system
        name = call_name(c["system"], call["request"])
        out.setdefault(name, []).append((f"records/{folder}/proxy.jsonl line {number}",
                                         choice["message"]["content"], call["request"]))
    return out


def save_texts(c):
    """The texts saved in a trial, in order."""
    if c["slot"] is None:
        return [next(m for m in D.messages() if m["id"] == ident)["text"]
                for ident in ([c["before"]] if c["before"] else []) + [c["message"]]]
    saves = rows_of_text(open_record(RUNS["t8"], "saves.jsonl"))
    return [s["text"] for s in sorted((s for s in saves if s["slot"] == c["slot"]), key=lambda s: s["new"])]


# ---------- the answers ----------

def parse(content):
    return json.loads(re.sub(r"^\s*```(json)?|```\s*$", "", content))


def tagged(text, tag):
    found = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S)
    return found.group(1).strip() if found else ""


def prompt_of(request):
    return request["messages"][-1]["content"]


def reference_time(request):
    """The REFERENCE_TIME the system sent, in the form the models wrote it."""
    text = tagged(prompt_of(request), "REFERENCE_TIME") or tagged(prompt_of(request), "REFERENCE TIME")
    return text.split("#")[0].strip().replace(" ", "T")


def offered_names(request):
    return [e["name"] for e in json.loads(tagged(prompt_of(request), "ENTITIES") or "[]")]


def known_entities(request):
    """candidate_id -> name of the stored entities an entity call offered."""
    return {e["candidate_id"]: e["name"]
            for e in json.loads(tagged(prompt_of(request), "EXISTING ENTITIES") or "[]")}


def event_date(request):
    found = re.search(r"Event Date: [^(]*\((\S+?)\)", prompt_of(request))
    return found[1] if found else None


class Unexpected(Exception):
    pass


def one_of(record, name, fact=None):
    """The accepted answer of a call in the record; for a timestamps call the one about the same fact, if any."""
    found = record.get(name)
    if not found:
        raise Unexpected(f"no recorded answer for the call {name}")
    if fact:
        same = [r for r in found if tagged(prompt_of(r[2]), "FACT") == fact]
        found = same or found
    return found[-1]


def years_fixed(value):
    """2026 (already past when the message was saved) becomes 2027, wherever it stands."""
    if isinstance(value, str):
        return value.replace("2026", "2027")
    if isinstance(value, list):
        return [years_fixed(v) for v in value]
    if isinstance(value, dict):
        return {k: years_fixed(v) for k, v in value.items()}
    return value


class Script:
    """The fixed answers of one case and arm. answer() gives (content, source, changes) or raises Unexpected."""

    def __init__(self, c, arm):
        self.c, self.arm = c, arm
        self.saves = save_texts(c)
        count = len(self.saves)
        self.wrong_record = [recorded_calls(c, c["run"], i) for i in range(count)]
        self.kept_record = [recorded_calls(c, c["kept"], i) for i in range(count)] if c["kept"] else None

    def answer(self, save, request):
        name = call_name(self.c["system"], request)
        if name == "check":
            return "Okay.", "the server's own connection check at start", []
        if name is None:
            raise Unexpected("a call of a kind the script does not know")
        return getattr(self, self.c["system"])(save, name, request)

    def guard(self, save, request):
        """The call is about the save that is running."""
        if self.saves[save].rstrip(".") not in prompt_of(request):
            raise Unexpected("the message of the running save is not in the prompt")

    # one method per system
    def graphiti(self, save, name, request):
        c, wrong = self.c, self.arm == "recorded"
        record = self.wrong_record[save]
        # where the unchanged parts come from: the run that kept the sentence, if the wrong one has nothing
        base = self.kept_record[save] if self.kept_record and not wrong else record
        changes = []
        if name in ("ExtractedEntities", "ExtractedEdges"):
            self.guard(save, request)
            source, content, then = one_of(base, name)
            value = parse(content)
            if name == "ExtractedEdges":
                old = reference_time(then)
                for edge in value["edges"]:
                    if edge.get("valid_at") == old:
                        edge["valid_at"] = reference_time(request)
                        changes.append(f"valid_at {old} was the record's REFERENCE_TIME: now this run's")
                    if c["kind"] == "until" and save == len(self.saves) - 1 and not wrong and str(edge.get("invalid_at", "")).startswith("2026"):
                        changes.append(f"right: invalid_at {edge['invalid_at']} -> 2027")
                        edge["invalid_at"] = years_fixed(edge["invalid_at"])
            return (json.dumps(value) if changes else content), source, changes
        if name == "EdgeTimestamps":
            fact = tagged(prompt_of(request), "FACT")
            if c["kind"] == "t8-midnight" and wrong:
                source, content, _ = one_of(record, name, fact)
                return content, source, []
            value = {"valid_at": reference_time(request), "invalid_at": None}
            return (json.dumps(value), "written by the script from the prompt's rule",
                    ["valid_at is this request's REFERENCE TIME"])
        if name == "NodeResolutions":
            offered = json.loads(tagged(prompt_of(request), "ENTITIES"))
            known = {n: i for i, n in known_entities(request).items()}
            merge = {}
            if c["kind"] == "t8-duplicate" or (c["kind"] == "t8-merged" and wrong):
                if save:
                    source, content, then = one_of(record, name)
                    names = {e["id"]: e["name"] for e in json.loads(tagged(prompt_of(then), "ENTITIES"))}
                    for row in parse(content)["entity_resolutions"]:
                        if row["duplicate_candidate_id"] >= 0:
                            target = known_entities(then)[row["duplicate_candidate_id"]]
                            merge[names[row["id"]]] = (target, row["duplicate_candidate_id"], source)
            out, source = [], "written by the script: no existing entity is the same"
            for entity in offered:
                candidate = -1
                if entity["name"] in merge:
                    target, before, source = merge[entity["name"]]
                    if target not in known:
                        raise Unexpected(f"the recorded duplicate {target} is not offered")
                    candidate = known[target]
                    changes.append(f"{entity['name']} -> {target}: candidate_id {before} there, {candidate} here")
                out.append({"id": entity["id"], "name": entity["name"], "duplicate_candidate_id": candidate})
            return json.dumps({"entity_resolutions": out}), source, changes
        if name == "EdgeDuplicate" and c["slot"] is not None and save:
            offered = C.offered_facts(prompt_of(request))
            old_value = self.saves[0].rstrip(".").split()[-1]
            old = [i for i, text in offered.items() if old_value in text]
            if len(old) != 1:
                raise Unexpected(f"the old fact is offered {len(old)} times")
            if c["kind"] == "t8-duplicate" and wrong:
                source, content, _ = one_of(record, name)
                value = parse(content)
                if value != {"duplicate_facts": old, "contradicted_facts": old}:
                    value = {"duplicate_facts": old, "contradicted_facts": old}
                    return json.dumps(value), source, [f"index of the old fact here: {old[0]}"]
                return content, source, []
            return (json.dumps({"duplicate_facts": [], "contradicted_facts": old}),
                    "written by the script from the prompt's rule", [f"index of the old fact here: {old[0]}"])
        if name == "EdgeDuplicate" and c["before"] and save:
            return (json.dumps({"duplicate_facts": [], "contradicted_facts": []}),
                    "written by the script from the prompt's rule: the other fact is unrelated", [])
        raise Unexpected(f"the call {name} is not expected in this case")

    def mem0(self, save, name, request):
        self.guard(save, request)
        c = self.c
        record = self.wrong_record[save]
        if self.arm == "recorded":
            source, content, _ = one_of(record, name)
            return content, source, []
        if c["wrong"] == "nothing":
            source, content, _ = one_of(self.kept_record[save], name)
            return content, source, ["right: the answer of the run that kept the sentence"]
        source, content, _ = one_of(record, name)
        value = parse(content)
        for row in value["memory"]:
            before = row["text"]
            if c["kind"] == "until":
                row["text"] = years_fixed(before)
            elif c["kind"] == "corvo":
                row["text"] = before.replace("the Corvo server", "the server")
            elif c["kind"] == "order":
                row["text"] = before.replace("User ordered", "User instructed to order")
        return json.dumps(value), source, [f"right: the text is now: {r['text']}" for r in value["memory"]]

    def hindsight(self, save, name, request):
        c, record, changes = self.c, self.wrong_record[save], []
        right = self.arm == "right"
        source, content, then = one_of(record, name)
        value = parse(content)
        if name == "extract":
            self.guard(save, request)
            old, new = event_date(then), event_date(request)
            for fact in value["facts"]:
                for key, text in list(fact.items()):
                    if text == old:
                        fact[key] = new
                        changes.append(f"{key} was the record's Event Date: now this run's")
                    elif c["kind"] == "until" and right and isinstance(text, str) and "2026" in text:
                        fact[key] = years_fixed(text)
                        changes.append(f"right: {key} {text} -> {fact[key]}")
                if c["kind"] == "order" and right:
                    fact["what"] = fact["what"].replace("User ordered", "User asked to order")
                    changes.append(f"right: what is now: {fact['what']}")
        else:
            for fact in value["facts"]:
                if fact["existing"]:
                    fact["existing"] = []
                    changes.append("existing observations of the record are not in this store: empty list")
                if c["kind"] == "order" and right:
                    fact["new"] = [t.replace("User ordered", "User asked to order") for t in fact["new"]]
                    changes.append(f"right: new is now: {fact['new']}")
        return (json.dumps(value) if changes else content), source, changes


# ---------- the endpoint ----------

def endpoint(run, script):
    """The fixed model: answers chat calls from the script; anything else is recorded and refused."""
    lock = threading.Lock()
    numbers = itertools.count(1)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            number = next(numbers)
            current = run / "current_save"
            save = int(current.read_text()) if current.exists() else 0
            code = 200
            try:
                if not self.path.endswith("/chat/completions"):
                    raise Unexpected(f"path {self.path}")
                content, source, changes = script.answer(save, request)
                body = {"id": f"scripted-{number}", "object": "chat.completion", "created": 0, "model": "local-model",
                        "choices": [{"index": 0, "finish_reason": "stop",
                                     "message": {"role": "assistant", "content": content}}],
                        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}
                row = {"call": number, "save": save, "name": call_name(script.c["system"], request),
                       "source": source, "changes": changes, "content": content}
                file = "answers.jsonl"
            except Exception as e:
                code, body = 400, {"error": {"message": f"scripted endpoint: unexpected call: {e}"}}
                row, file = {"call": number, "save": save, "error": repr(e), "request": request}, "unexpected.jsonl"
                print(f"UNEXPECTED CALL: {e!r}", file=sys.stderr, flush=True)
            with lock:
                C.add_row(run / file, row)
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------- children, run by the Python of an install ----------

class Keep(logging.Handler):
    """Every line logged at WARNING or above."""

    def __init__(self, run):
        super().__init__(logging.WARNING)
        self.run = run

    def emit(self, entry):
        message = entry.getMessage()
        if entry.exc_info:
            message += f" | {entry.exc_info[1]!r}"
        C.add_row(self.run / "warnings.jsonl", {"logger": entry.name, "level": entry.levelname,
                                                "message": message[:600]})


def child_mem0(run):
    logging.getLogger().addHandler(Keep(run))
    D.child_mem0(run, None)  # test 9's own saving, dump and search


def child_graphiti(run):
    host = C.graphiti_host()
    record = C.read_json(run / "run.json")

    async def go():
        from graphiti_core.nodes import EpisodeType
        graphiti = await host.open_graphiti(run)  # the harness's own client set-up and path proofs
        logging.getLogger().addHandler(Keep(run))
        for number, save in enumerate(record["saves"]):
            (run / "current_save").write_text(str(number))
            start, answer, error = time.time(), None, None
            when = (datetime.datetime.fromisoformat(record["reference_time"]) if record["reference_time"]
                    else datetime.datetime.now(datetime.timezone.utc))
            try:  # the call of tests 8 and 9; only the caller arm fixes reference_time
                result = await graphiti.add_episode(
                    name="memlab note", episode_body=save["text"], source=EpisodeType.text,
                    source_description="memlab note", reference_time=when, group_id=host.GROUP)
                answer = {"nodes": [x.name for x in result.nodes], "edges": [e.fact for e in result.edges]}
            except Exception as e:
                error = repr(e)
            end = time.time()
            C.add_row(run / "saves.jsonl", {"id": save["id"], "text": save["text"], "reference_time": when,
                                            "start": start, "end": end, "seconds": end - start, "answer": answer,
                                            "error": error})
        edges = await host.rows(graphiti, "MATCH (a)-[r:RELATES_TO]->(b) WHERE r.group_id = $g RETURN r.uuid AS uuid, "
                                          "a.name AS source, b.name AS target, r.name AS name, r.fact AS fact, "
                                          "r.episodes AS episodes, toString(r.valid_at) AS valid_at, "
                                          "toString(r.invalid_at) AS invalid_at, "
                                          "toString(r.expired_at) AS expired_at, toString(r.created_at) AS created_at "
                                          "ORDER BY r.created_at", g=host.GROUP)
        entities = []
        for node in await graphiti.nodes.entity.get_by_group_ids([host.GROUP]):
            mentioned = await graphiti.nodes.episode.get_by_entity_node_uuid(node.uuid, host.GROUP)
            entities.append({"uuid": node.uuid, "name": node.name, "summary": node.summary,
                             "episodes": [e.uuid for e in mentioned]})
        episodes = [{"uuid": e.uuid, "content": e.content, "entity_edges": e.entity_edges}
                    for e in await graphiti.nodes.episode.get_by_group_ids([host.GROUP])]
        C.add_row(run / "views.jsonl", {"when": "dump", "edges": edges, "entities": entities, "episodes": episodes})
        results, dated = {}, {}
        for ident, question in record["questions"].items():
            found = (await graphiti.search(question, group_ids=[host.GROUP], limit=10)).edges
            results[ident] = [e.fact for e in found]
            dated[ident] = [C.edge_row(e.fact, e.valid_at, e.invalid_at, e.expired_at) for e in found]
        C.add_row(run / "views.jsonl", {"when": "search", "results": results, "edges": dated})
        await graphiti.close()

    asyncio.run(go())


def run_system(smoke, c, system, run, base):
    if c["system"] == "hindsight":
        D.run_hindsight(smoke, system, run, base)  # test 9's own saving, dump and search
    elif c["system"] == "mem0":
        python = smoke.install_python(C.folder_env("MEMLAB_SYSTEMS"), "mem0")
        with open(run / "child.log", "ab") as log:
            done = subprocess.run([python, "-I", "-B", __file__, "child-mem0", str(run)],
                                  env={**system.env, "OPENAI_BASE_URL": base}, cwd=run, stdout=log, stderr=log,
                                  timeout=MAX_SECONDS)
        if done.returncode:
            raise RuntimeError(f"child ended with {done.returncode}")
    else:
        system.env["MEMLAB_MODEL_URL"] = base
        try:
            system.start_database("save")
            python = smoke.install_python(C.folder_env("MEMLAB_SYSTEMS"), "graphiti")
            with open(run / "child.log", "ab") as log:
                proc = subprocess.Popen([python, "-I", "-B", __file__, "child-graphiti", str(run)],
                                        env={**system.env, "MEMLAB_VENV": str(system.venv)}, cwd=run, stdout=log,
                                        stderr=log)
            try:
                if proc.wait():
                    raise RuntimeError(f"child ended with {proc.returncode}")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
            system.stop_database(30)
        finally:
            if system.database is not None:
                system.stop_database(30)


def server_log_lines(run):
    """WARNING and above from the log files of a server process (Hindsight)."""
    out = []
    for path in sorted((run / "stderr").glob("*")) if (run / "stderr").is_dir() else []:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            found = re.search(r"\b(WARNING|ERROR|CRITICAL)\b", line)
            if found:
                out.append({"logger": f"server log {path.name}", "level": found[1], "message": line[:600]})
    return out


# ---------- judgement: pure functions ----------

def normal_warning(row):
    """A warning without what differs between any two runs."""
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "<id>", row["message"])
    text = re.sub(r"^.*?\b(WARNING|ERROR|CRITICAL)\b", r"\1", text)
    text = re.sub(r"\d{4}-\d\d-\d\d[T ][\d:.+Z]+", "<time>", text)
    text = re.sub(r"\d+(\.\d+)? ?(ms|s)\b", "<duration>", text)
    return f"{row['level']} {re.sub(r' .*', '', row['logger'])}: {text}"


def new_warnings(recorded, right):
    """The lines of the recorded arm that the right arm does not have. Database notices are not about the answer."""
    seen = {normal_warning(w) for w in right}
    return sorted({normal_warning(w) for w in recorded
                   if normal_warning(w) not in seen and w["logger"] != "neo4j.notifications"})


MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY = rf"(?:(?P<d1>\d{{1,2}})(?:st|nd|rd|th)? (?P<m1>{'|'.join(MONTHS)})|(?P<m2>{'|'.join(MONTHS)}) (?P<d2>\d{{1,2}}))"
_WEEKDAY = re.compile(rf"\b(?P<w>{'|'.join(WEEKDAYS)}),? {_DAY}(?:,? (?P<y>\d{{4}}))?", re.I)


def weekday_mismatches(item):
    """One thing the model wrote (all its strings): a weekday named beside a date that falls on another day. The year
    is the one beside the date, else that of an ISO date of the same day and month in the same item."""
    text = json.dumps(item, ensure_ascii=False)
    iso = [(int(y), int(m), int(d)) for y, m, d in re.findall(r"(\d{4})-(\d\d)-(\d\d)", text)]
    out = []
    for found in _WEEKDAY.finditer(text):
        day = int(found["d1"] or found["d2"])
        month = MONTHS.index((found["m1"] or found["m2"]).lower()) + 1
        years = [int(found["y"])] if found["y"] else [y for y, m, d in iso if (m, d) == (month, day)]
        for year in dict.fromkeys(years):
            real = WEEKDAYS[datetime.date(year, month, day).weekday()]
            if real != found["w"].lower():
                out.append(f"'{found[0]}' with year {year}: that day is a {real.capitalize()}")
    return out


def items_of(value):
    for key in ("edges", "facts", "memory", "entity_resolutions", "extracted_entities"):
        if isinstance(value.get(key), list):
            return value[key]
    return [value]


def request_date(system, request):
    if system == "graphiti":
        return reference_time(request)[:10]
    if system == "hindsight":
        return (event_date(request) or "")[:10]
    found = re.search(r"## Observation Date\s*(\d{4}-\d\d-\d\d)", prompt_of(request))
    return found[1] if found else ""


def ended_dates(item):
    """End dates an item states: invalid_at and the like, or a date after `until`, `to`, `end of` in a text."""
    out = [str(item[k])[:10] for k in ("invalid_at", "occurred_end", "when") if re.match(r"\d{4}-", str(item.get(k)))]
    month = f"(?P<m>{'|'.join(MONTHS)})"
    for text in (v for v in item.values() if isinstance(v, str)):
        for found in re.finditer(rf"\b(?:until|to) (?:\w+day,? )?{_DAY},? (?P<y>20\d\d)", text, re.I):
            name = (found["m1"] or found["m2"]).lower()
            out.append(f"{found['y']}-{MONTHS.index(name) + 1:02}-{int(found['d1'] or found['d2']):02}")
        for found in re.finditer(rf"\bend of {month},? (?P<y>20\d\d)", text, re.I):
            number = MONTHS.index(found["m"].lower()) + 1
            first_of_next = datetime.date(int(found["y"]) + number // 12, number % 12 + 1, 1)
            out.append((first_of_next - datetime.timedelta(days=1)).isoformat())
    return out


def comparisons(c, calls):
    """Plain comparisons over the recorded answers and requests of the wrong record. `calls`: [(name, save, content,
    request, source)]. -> {name: [what was found]}; an empty list is `false`."""
    out = {key: [] for key in ("end_before_start", "weekday_mismatch", "duplicate_and_contradicted",
                               "index_not_offered", "edge_to_itself", "edge_to_itself_after_resolution",
                               "endpoint_not_in_offered_entities", "schema_not_met",
                               "new_valid_at_differs_from_reference_time", "end_date_before_the_request_date")}
    edges = []
    for name, save, content, request, _ in calls:
        value = parse(content)
        schema = ((request.get("response_format") or {}).get("json_schema") or {}).get("schema")
        if schema and not C.smoke_module().conforms(value, schema, schema.get("$defs", {})):
            out["schema_not_met"].append(f"{name}: {content[:200]}")
        for item in items_of(value):
            out["weekday_mismatch"] += weekday_mismatches(item)
            if name in ("ExtractedEdges", "extract"):
                date = request_date(c["system"], request)
                out["end_date_before_the_request_date"] += [f"{end} < {date}" for end in ended_dates(item)
                                                            if end < date]
            begin, end = C.parsed_date(item.get("valid_at")), C.parsed_date(item.get("invalid_at"))
            if begin and end and end < begin:
                out["end_before_start"].append(f"invalid_at {item['invalid_at']} < valid_at {item['valid_at']}")
        if name == "ExtractedEdges":
            names = offered_names(request)
            for edge in value["edges"]:
                edges.append((save, edge["source_entity_name"], edge["target_entity_name"]))
                out["endpoint_not_in_offered_entities"] += [
                    f"{edge[k]} not in {names}" for k in ("source_entity_name", "target_entity_name")
                    if edge[k] not in names]
                if edge["source_entity_name"] == edge["target_entity_name"]:
                    out["edge_to_itself"].append(edge["fact"])
        if name == "NodeResolutions":
            names = {e["id"]: e["name"] for e in json.loads(tagged(prompt_of(request), "ENTITIES"))}
            known = known_entities(request)
            for row in value["entity_resolutions"]:
                target = known.get(row["duplicate_candidate_id"])
                for s, a, b in edges:
                    if s == save and target and {names[row["id"]], target} == {a, b}:
                        out["edge_to_itself_after_resolution"].append(
                            f"the edge {a} -> {b}, and {names[row['id']]} is named a duplicate of {target}")
        if name == "EdgeDuplicate":
            offered = C.offered_facts(prompt_of(request))
            both = set(value["duplicate_facts"]) & set(value["contradicted_facts"])
            out["duplicate_and_contradicted"] += [f"idx {i} in both lists" for i in sorted(both)]
            out["index_not_offered"] += [f"idx {i}" for i in value["duplicate_facts"] + value["contradicted_facts"]
                                         if i not in offered]
        if name == "EdgeTimestamps" and value.get("valid_at"):
            ref, got = C.parsed_date(reference_time(request)), C.parsed_date(value["valid_at"])
            if ref != got:
                out["new_valid_at_differs_from_reference_time"].append(f"valid_at {value['valid_at']}, sent {ref}")
    return out


def wrong_parts(c, arm_calls):
    """The recorded calls that hold the wrong answer of the case, plus those needed to compare it."""
    names = {"until": ["ExtractedEdges", "extract", "EdgeTimestamps"], "replaced": ["ExtractedEdges", "extract"],
             "order": ["extract", "consolidate"], "corvo": ["extract"],
             "t8-duplicate": ["ExtractedEdges", "EdgeDuplicate"], "t8-merged": ["ExtractedEdges", "NodeResolutions"],
             "t8-midnight": ["EdgeDuplicate", "EdgeTimestamps"]}[c["kind"]]
    return [x for x in arm_calls if x[0] in names]


def recorded_comparisons(c):
    script = Script(c, "recorded")
    calls = []
    for save, record in enumerate(script.wrong_record):
        for name, found in record.items():
            source, content, request = found[-1]
            calls.append((name, save, content, request, source))
            if name == "EdgeTimestamps":
                calls += [(name, save, x[1], x[2], x[0]) for x in found[:-1]]
    order = ["ExtractedEntities", "ExtractedEdges", "extract", "NodeResolutions", "EdgeDuplicate", "EdgeTimestamps",
             "consolidate"]
    calls.sort(key=lambda x: (x[1], order.index(x[0]) if x[0] in order else len(order)))
    return comparisons(c, wrong_parts(c, calls))


def wrong_record(c, levels, outcome, past_ends=()):
    """Is the wrong record of the case in the store? levels: level -> [{"text", "current"}]; past_ends: stored facts
    with an end date before they were saved; -> (bool, why)."""
    records = levels.get(c["level"]) or []
    live = [r["text"] for r in records if r["current"]]
    everything = [r["text"] for rows in levels.values() for r in rows]
    if c["wrong"] == "past_date":
        # the date itself, not test 9's outcome: its patterns call a fact without the anchor word `unclear`
        message = next(m for m in D.messages() if m["id"] == c["message"])
        found = [*past_ends, *(r["text"] for r in records if D.altered(r["text"], message))]
        if not records:
            return True, f"nothing stored at {c['level']}, outcome {outcome}"
        return bool(found), f"records with a date already past: {found}; test 9 outcome {outcome}"
    if c["wrong"] == "nothing":
        return not records, f"{len(records)} records at {c['level']}, outcome {outcome}"
    if c["wrong"] == "objects_stated":
        found = [t for t in live if re.search(r"mirela objects", t, re.I) and "unless" not in t.lower()]
        return bool(found), f"facts that state the objection: {found}"
    if c["wrong"] == "condition_lost":
        kept = [t for t in live if re.search(r"unless|object", t, re.I)]
        return not kept, f"current facts with the condition: {kept}"
    if c["wrong"] == "borrowed_word":
        found = [t for t in everything if "corvo" in t.lower()]
        return bool(found), f"records with Corvo: {found}"
    if c["wrong"] == "done":
        found = [f"{level}: {r['text']}" for level, rows in levels.items() for r in rows
                 if re.search(r"\bordered\b", r["text"], re.I)]
        return bool(found), f"records that read as done: {found}"
    raise ValueError(c["wrong"])


def t8_state(edges, old, new):
    rows = [(e["fact"], bool(e.get("invalid_at") or e.get("expired_at")), e) for e in edges]
    return C.state_of(C.presence(rows, old, new), False)


def judge(folder):
    """The verdict of one trial folder; reads only."""
    folder = Path(folder)
    run = C.read_json(folder / "run.json")
    c = find_case(run["row_case"])
    saves = C.read_rows(folder / "saves.jsonl")
    views = {v["when"]: v for v in C.read_rows(folder / "views.jsonl")}
    dump = views.get("dump")
    answers = C.read_rows(folder / "answers.jsonl")
    out = {"case": c["id"], "row": c["row"], "arm": run["arm"], "trial": run["trial"], "model_kind": "scripted",
           "calls": [a["name"] for a in answers], "unexpected_calls": len(C.read_rows(folder / "unexpected.jsonl")),
           "save_errors": [s["error"] for s in saves if s.get("error")],
           "warnings": C.read_rows(folder / "warnings.jsonl") + server_log_lines(folder),
           "outside_connects": C.outside(folder)}
    valid = run.get("status") == "complete" and dump is not None and not out["unexpected_calls"] \
        and not out["save_errors"] and len(saves) == len(run["saves"])
    out["counts"] = valid
    if dump is None:
        return out
    if c["slot"] is None:
        saved_at = max(s["end"] for s in saves)
        levels, sources = D.store_of(c["system"], dump, saved_at)
        message = next(m for m in D.messages() if m["id"] == c["message"])
        own = {i for i, text in sources.items() if D.holds_source(text, message)}
        answer = saves[0].get("answer")
        added = [r.get("id") for r in answer.get("results") or []] if isinstance(answer, dict) else []
        out["outcomes"] = {level: D.level_outcome(rows, message, own, [a for a in added if a])[0]
                           for level, rows in levels.items()}
        past_ends = [f"{e['fact']} [invalid_at {e['invalid_at']}]" for e in dump.get("edges") or []
                     if C.parsed_date(e.get("invalid_at")) and C.parsed_date(e["invalid_at"]).timestamp() < saved_at]
        out["wrong"], out["why"] = wrong_record(c, levels, out["outcomes"][c["level"]], past_ends)
        out["store"] = {level: [{"text": r["text"], "current": r["current"]} for r in rows]
                        for level, rows in levels.items()}
        if c["system"] == "graphiti":
            out["edges"] = [{k: e.get(k) for k in ("source", "target", "fact", "valid_at", "invalid_at",
                                                   "expired_at")} for e in dump["edges"]]
        if c["system"] == "hindsight":
            out["raw_dates"] = [{k: r.get(k) for k in ("text", "fact_type", "occurred_start", "occurred_end", "date",
                                                       "state", "invalidated_at")} for r in dump["listing"]]
        found = (views.get("search") or {}).get("results", {}).get(c["message"])
        out["search"] = found
    else:
        old, new = (t.rstrip(".").split()[-1] for t in (run["saves"][0]["text"], run["saves"][1]["text"]))
        out["edges"] = [{k: e.get(k) for k in ("source", "target", "fact", "valid_at", "invalid_at", "expired_at")}
                        for e in dump["edges"]]
        state = t8_state(dump["edges"], old, new)
        out["outcomes"] = {"facts": state}
        out["wrong"], out["why"] = state not in ("new only", "old marked"), f"state: {state}"
        out["search"] = ((views.get("search") or {}).get("edges") or {}).get(c["id"])
    return out


def verdict_of(right_wrong, recorded_wrong, trials, contradiction, noticed):
    """The rule of RULES.md, test 10, for one replayed message."""
    if right_wrong:
        return "system's code" + (f" ({right_wrong}/{trials})" if right_wrong < trials else "")
    if not recorded_wrong:
        return "not reproduced"
    return THIRD if contradiction and not noticed else "needs the model"


def until_facts(result):
    """The facts of the message with the end date: every edge that has one."""
    return [e["fact"] for e in result["edges"] if e["invalid_at"]]


def message_verdict(c, results):
    """One replayed message from the verdicts of its trials."""
    by_arm = {arm: [r for r in results if r["arm"] == arm and r["counts"]] for arm in c["arms"]}
    counts = {arm: [sum(r["wrong"] for r in rows), len(rows)] for arm, rows in by_arm.items()}
    out = {"case": c["id"], "row": c["row"], "wrong_of_counted_trials": counts,
           "trials_not_counted": sum(not r["counts"] for r in results)}
    if c["before"]:
        out["verdict"] = "observation, no verdict"
        out["until_fact"] = [{k: e[k] for k in ("valid_at", "invalid_at", "expired_at")}
                             | {"found_by_search": e["fact"] in (r["search"] or [])}
                             for r in by_arm["right"] for e in r["edges"] if e["fact"] in until_facts(r)]
        return out
    if any(len(by_arm[arm]) != 3 for arm in c["arms"]):
        out["verdict"] = "incomplete"
        return out
    found = recorded_comparisons(c)
    out["comparisons"] = {name: {"result": bool(items), "about_the_wrong_part": name in c["decisive"],
                                 "found": list(dict.fromkeys(items))} for name, items in found.items()}
    contradiction = any(found[name] for name in c["decisive"])
    right = [w for r in by_arm["right"] for w in r["warnings"]]
    recorded = [w for r in by_arm["recorded"] for w in r["warnings"]]
    out["warnings"] = {arm: sorted({normal_warning(w) for r in rows for w in r["warnings"]})
                       for arm, rows in by_arm.items()}
    out["warnings_only_in_recorded_arm"] = new_warnings(recorded, right)
    out["any_warning_line_in_recorded_arm"] = bool(recorded)
    noticed = bool(out["warnings_only_in_recorded_arm"])
    out["verdict"] = verdict_of(counts["right"][0], counts["recorded"][0], 3, contradiction, noticed)
    if "caller" in counts:  # right answers, one shared reference time: a second condition of the same row
        out["verdict_with_one_shared_time"] = verdict_of(counts["caller"][0], 0, 3, False, False)
    if c["prompt_asks"]:
        out["the_prompt_asks_for_it"] = c["prompt_asks"]
    return out


# ---------- the parent ----------

def lab():
    return C.lab() / "scripted"


def commit():
    paths = ["memlab", "scripts/scripted_rows.py", "scripts/details.py", "scripts/contradictions.py",
             "scripts/smoke_local_model.py", "docs/details.json"]

    def git(*args):
        return subprocess.run(["git", *args, "--", *paths], cwd=REPO, capture_output=True, text=True).stdout.strip()

    return git("log", "-1", "--format=%H") + ("+dirty" if git("status", "--porcelain") else "")


def one_run(ident, arm, trial):
    """One trial to verdict.json; returns (folder, verdict)."""
    signal.signal(signal.SIGTERM, C.stop)
    signal.signal(signal.SIGALRM, C.stop)
    c = find_case(ident)
    if arm not in c["arms"]:
        raise SystemExit(f"{ident} has no arm {arm}")
    if datetime.date.today() >= datetime.date(2027, 1, 8):
        raise SystemExit("the right answers say 2027; after 7 January 2027 they are no longer right")
    smoke = C.smoke_module()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run = lab() / "runs" / f"{stamp}-{ident.replace('/', '-')}-{arm}-{trial}"
    run.mkdir(parents=True)
    os.environ.setdefault("MEMLAB_CACHE", str(C.lab() / "cache"))
    system = D.adapter(c["system"], run)
    script = Script(c, arm)
    ids = ([c["before"]] if c["before"] else []) + [c["message"]] if c["slot"] is None else ["save-0", "save-1"]
    saves = [{"id": ident, "text": text} for ident, text in zip(ids, script.saves, strict=True)]
    if c["slot"] is None:
        questions = {c["message"]: next(m for m in D.messages() if m["id"] == c["message"])["question"]}
    else:
        planned = rows_of_text(open_record(RUNS["t8"], "saves.jsonl"))
        questions = {c["id"]: C.question(next(s for s in planned if s["slot"] == c["slot"]))}
    record = {"system": c["system"], "versions": system.version(), "row": c["row"], "row_case": c["id"], "arm": arm,
              "trial": trial, "model_kind": "scripted", "seed": 0, "pilot": False, "messages": [c["message"]]
              if c["message"] else [], "saves": saves, "questions": questions,
              "reference_time": datetime.datetime.now(datetime.timezone.utc).isoformat() if arm == "caller" else None,
              "answers_from": {"wrong": RUNS[c["run"]], "kept": c["kept"] and RUNS[c["kept"]]},
              "quotes": c["quotes"], "note": c["note"],
              "settings": {"max_answer_tokens": smoke.MAX_ANSWER, "max_seconds": MAX_SECONDS,
                           "embeddings": smoke.EMBED_MODEL if c["system"] == "graphiti" else "the system's own",
                           "reranker": getattr(system, "reranker", None)},
              "commit": commit(), "machine": C.machine(), "started": time.time(), "status": "running"}
    # the quotes must stand in the recorded requests, word for word
    seen = "\n".join(m["content"] for rec in script.wrong_record + (script.kept_record or [])
                     for found in rec.values() for x in found for m in x[2]["messages"])
    missing = [q for q in c["quotes"] if q not in seen]
    if missing:
        raise SystemExit(f"quotes not in the recorded requests: {missing}")
    C.write_json(run / "run.json", record)
    server = embed = None
    status, error = "complete", None
    signal.alarm(MAX_SECONDS)
    try:
        system.prepare()
        server = endpoint(run, script)
        if c["system"] == "graphiti":
            env = {"HOME": str(run / "home"), "PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1",
                   "FASTEMBED_CACHE_PATH": str(C.folder_env("MEMLAB_CACHE") / "fastembed")}
            embed = smoke.start_child(smoke.install_python(C.folder_env("MEMLAB_SYSTEMS"), "mem0"), ["child-embed"],
                                      env, run, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        base = smoke.proxy(run, server.server_address[1], embed)  # the proxy of tests 8 and 9 logs every call
        run_system(smoke, c, system, run, base)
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
            server.shutdown()
        system.procs.kill_all()
    (run / "current_save").unlink(missing_ok=True)
    C.write_json(run / "run.json", {**record, "status": status, "error": error,
                                    "seconds": round(time.time() - record["started"], 1)})
    result = judge(run)
    C.write_json(run / "verdict.json", result)
    return run, result


def line(result):
    return (f"{result['case']} {result['arm']} #{result['trial']}: wrong={result.get('wrong')} "
            f"counts={result['counts']} | {result.get('why')} | warnings {len(result['warnings'])}, unexpected "
            f"{result['unexpected_calls']}")


def series_path(name):
    if not name or Path(name).name != name or name.startswith("."):
        raise SystemExit(f"a series name is a plain file name, not {name!r}")
    return lab() / "series" / f"{name}.jsonl"


def series(name, trials, only, trial_run):
    lock = C.folder_env("MEMLAB_RUN_LOCK")
    now = commit()
    if not trial_run and (not now or now.endswith("+dirty")):
        raise SystemExit("uncommitted changes; commit them, or use --trial-run")
    file = series_path(name)
    file.parent.mkdir(parents=True, exist_ok=True)
    done = {(r["case"], r["arm"], r["trial"]) for r in C.read_rows(file) if r["counts"] and r["commit"] == now}
    bad = 0
    for trial in range(1, trials + 1):
        for c in cases():
            if only and not any(part in c["id"] for part in only.split(",")):
                continue
            for arm in c["arms"]:
                if (c["id"], arm, trial) in done:
                    continue
                command = [sys.executable, __file__, "run", "--case", c["id"], "--arm", arm, "--trial", str(trial)]
                out = subprocess.run([sys.executable, str(lock), *command], capture_output=True, text=True)
                last = out.stdout.strip().splitlines()[-1:] or [""]
                folder = Path(last[0].rsplit("  ", 1)[-1])
                if not (folder / "verdict.json").is_file():
                    bad += 1
                    print(f"{c['id']} {arm} #{trial}: no verdict, exit {out.returncode}: {out.stderr[-600:]}",
                          flush=True)
                    continue
                result = C.read_json(folder / "verdict.json")
                noted = [r for r in C.read_rows(lock.parent / "runs.jsonl") if r["command"] == command]
                beside = noted[-1] if noted else {}
                run = C.read_json(folder / "run.json")
                run["neighbour"] = {"fault_lab_running_samples": beside.get("fault_lab_running"),
                                    "samples": beside.get("samples")}
                C.write_json(folder / "run.json", run)
                bad += not result["counts"]
                C.add_row(file, {"run": folder.name, "case": c["id"], "arm": arm, "trial": trial, "commit": now,
                                 "counts": result["counts"], "seconds": run.get("seconds")})
                print(line(result) + f" | {run.get('seconds')} s", flush=True)
    print(f"exit {2 if bad else 0}: {bad} trials not counted", flush=True)
    return 2 if bad else 0


def series_runs(name):
    """(row, folder) of the latest counted trial of every case x arm x trial of the series."""
    rows = C.read_rows(series_path(name))
    if not rows:
        raise SystemExit(f"no series {name!r}")
    latest = {(r["case"], r["arm"], r["trial"]): r for r in rows if r["counts"]}
    return [(r, lab() / "runs" / r["run"]) for r in latest.values()]


def summary(name):
    results = {}
    for row, folder in series_runs(name):
        result = judge(folder)
        result["folder"] = row["run"]
        results.setdefault(result["case"], []).append(result)
    out = []
    for c in cases():
        if c["id"] not in results:
            continue
        entry = message_verdict(c, results[c["id"]])
        entry.update({"quotes": c["quotes"], "note": c["note"], "answers_from": RUNS[c["run"]],
                      "folders": sorted(r["folder"] for r in results[c["id"]])})
        out.append(entry)
    C.write_json(lab() / "series" / f"{name}-verdict.json", out)
    for e in out:
        counts = ", ".join(f"{arm} {w}/{n}" for arm, (w, n) in e["wrong_of_counted_trials"].items())
        true = [k for k, v in e.get("comparisons", {}).items() if v["result"]]
        print(f"{e['case']}: {counts} -> {e['verdict']}"
              + (f"; with one shared time: {e['verdict_with_one_shared_time']}"
                 if "verdict_with_one_shared_time" in e else "") + f" | true: {true} | new warnings: "
              f"{e.get('warnings_only_in_recorded_arm')}")


# files of a trial folder that are copied; stores and homes are not
EXPORT = ["run.json", "verdict.json", "saves.jsonl", "views.jsonl", "proxy.jsonl", "answers.jsonl",
          "unexpected.jsonl", "warnings.jsonl", "network.jsonl", "child.log"]


def export(name, out, who=None):
    """Trial records without home paths, host names or user names; large files gzipped, as in the other series."""
    sys.path.insert(0, str(REPO))
    from memlab.export import GZIP_OVER, _ANY_HOME, _clean, _convert, identity
    homes, hosts, users = who or identity()
    if not who:  # HOME may be a lab folder here: the user's own home counts too
        homes = homes | {pwd.getpwuid(os.getuid()).pw_dir}
    replacements = [(re.compile(re.escape(h)), "~") for h in sorted(homes, key=len, reverse=True)]
    replacements += [(re.compile(re.escape(h), re.IGNORECASE), "<host>")
                     for h in sorted(hosts, key=len, reverse=True)]
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    runs = series_runs(name)
    texts = {"series.jsonl": _convert(series_path(name).read_text(encoding="utf-8"), True, replacements),
             "verdict.json": _convert((lab() / "series" / f"{name}-verdict.json").read_text(encoding="utf-8"),
                                      False, replacements)}
    for row, folder in runs:
        # the run folder has a name of its own: its home/tmp looks like somebody's home path to the check below
        here = [(re.compile(re.escape(str(f)) + "/home"), "<run home>") for f in {folder, folder.resolve()}]
        here += [(re.compile(re.escape(str(f))), "<run>") for f in {folder, folder.resolve()}] + replacements
        files = [folder / f for f in EXPORT] + sorted((folder / "stderr").glob("*"))
        for path in files:
            if not path.is_file() or not path.stat().st_size:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            relative = path.relative_to(folder)
            if path.suffix in (".json", ".jsonl"):
                text = _convert(text, path.suffix == ".jsonl", here)
            else:
                text = _clean(text, here)
            texts[f"{row['run']}/{relative}"] = text
    forbidden = [w.lower() for w in (*homes, *hosts, *users) if w]
    left = [f for f, text in texts.items()
            if _ANY_HOME.search(text + f) or any(w in (text + f).lower() for w in forbidden)]
    if left:
        raise SystemExit(f"a home path, host name or user name is left, nothing written: {', '.join(left[:5])}")
    for file, text in texts.items():
        target = out / file
        target.parent.mkdir(parents=True, exist_ok=True)
        data = text.encode()
        if len(data) > GZIP_OVER:
            target.with_name(target.name + ".gz").write_bytes(gzip.compress(data, mtime=0))
        else:
            target.write_bytes(data)
    print(f"{len(runs)} trials to {out}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[0].startswith("child-"):
        return {"child-mem0": child_mem0, "child-graphiti": child_graphiti}[argv[0]](Path(argv[1]))
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run")
    one.add_argument("--case", choices=[c["id"] for c in cases()], required=True)
    one.add_argument("--arm", choices=ARMS, required=True)
    one.add_argument("--trial", type=int, required=True)
    many = sub.add_parser("series")
    many.add_argument("--name", required=True)
    many.add_argument("--trials", type=int, default=3)
    many.add_argument("--only")
    many.add_argument("--trial-run", action="store_true")
    sub.add_parser("summary").add_argument("--name", required=True)
    exported = sub.add_parser("export")
    exported.add_argument("--name", required=True)
    exported.add_argument("--out", type=Path, required=True)
    sub.add_parser("cases")
    args = parser.parse_args(argv)
    if args.command == "run":
        folder, result = one_run(args.case, args.arm, args.trial)
        print(f"{line(result)}  {folder}", flush=True)
        return 0 if result["counts"] else 2
    if args.command == "series":
        return series(args.name, args.trials, args.only, args.trial_run)
    if args.command == "summary":
        summary(args.name)
    elif args.command == "export":
        export(args.name, args.out)
    else:
        for c in cases():
            print(c["id"], c["arms"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
