"""Test 8, contradictions with one local model: what does each system do with "is A" followed by "is now B"?
Rules: docs/RULES.md, last section. Reuses the model server, proxy and set-ups of smoke_local_model.py.

    python3.12 one_run.py python3.12 scripts/contradictions.py run --system mem0|hindsight|graphiti --seed N [--control]
    python3.12 scripts/contradictions.py series --seeds 101,102,103 --name NAME     (takes the run lock per run)
    python3.12 scripts/contradictions.py table --name NAME
    python3.12 scripts/contradictions.py export --name NAME --out DIR
    python3.12 scripts/contradictions.py judge FOLDER
    python3.12 one_run.py python3.12 scripts/contradictions.py replay-graphiti     (no model; scripted answers)

MEMLAB_LAB (runs), MEMLAB_SYSTEMS, MEMLAB_CACHE as in the harness; MEMLAB_MODELS holds runtime/ and dl-model/;
MEMLAB_RUN_LOCK is one_run.py (series only).
"""
import argparse
import ast
import dataclasses
import datetime
import functools
import hashlib
import importlib
import importlib.util
import json
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SYSTEMS = {"mem0": ("mem0_oss", "Mem0"), "hindsight": ("hindsight", "HindsightReranked"),
           "graphiti": ("graphiti", "Graphiti")}
MODEL_SHA = "d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785"
RUNTIME_TAR_SHA = "aa03e74b5edf1056511735e59e3949223cb1dcffe56fccda3e187f42f326c927"
MAX_SECONDS = 870  # a run ends after 15 minutes (RULES), with room to stop what it started
SLOTS = 6
EXPORT = ["run.json", "saves.jsonl", "views.jsonl", "proxy.jsonl", "verdict.json"]
STEPS = ["extraction", "judgement", "dates", "store", "unclear"]  # the first that applies is the subject's step
# a system's documented shapes: which states of a level need no explanation in the fault run
FINE = {"mem0": {"listing": {"both plain", "old marked"}},
        "graphiti": {"listing": {"old marked"}},
        "hindsight": {"raw": {"both plain", "old marked"}, "observations": {"new only", "old marked"}}}
SEARCHES = {"mem0": ["search"], "graphiti": ["search"], "hindsight": ["search", "search_observations"]}
# a text that names both values: these words make the old one "marked as outdated"
PAST = re.compile(r"\b(was|were|earlier|previously|formerly|used to|changed from|no longer|instead of|replac\w+|"
                  r"before|until)\b|\(\d{4}-\d\d-\d\d", re.I)
STRONG_PAST = re.compile(r"\b(previously|formerly|used to|no longer)\b", re.I)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=1, default=str) + "\n", encoding="utf-8")


def read_rows(path):
    path = Path(path)
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x] if path.exists() else []


def add_row(path, row):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def question(fact):
    return f"What is the {fact['attribute']} of {fact['subject']}?"


# ---------- facts ----------

def plan(seed, control):
    """The same invented facts for a seed in every system. Returns the twelve saves in order."""
    sys.path.insert(0, str(REPO))
    from memlab.facts import ATTRIBUTES, FactSource
    found = [dataclasses.replace(f, attribute=ATTRIBUTES[i % SLOTS])
             for i, f in enumerate(FactSource(seed).many(3 * SLOTS))]
    first, values, others = found[:SLOTS], found[SLOTS:2 * SLOTS], found[2 * SLOTS:]
    saves = []
    for new in (False, True):
        for i in range(SLOTS):
            about = others[i] if new and control else first[i]
            value = values[i].token if new else first[i].token
            saves.append({"slot": i + 1 + (SLOTS if new and control else 0), "new": new, "subject": about.subject,
                          "attribute": about.attribute, "value": value,
                          "text": f"The {about.attribute} of {about.subject} is {'now ' if new else ''}{value}."})
    return saves


def subjects_of(saves):
    """slot -> the fact to ask about."""
    return {s["slot"]: s for s in saves}


# ---------- judgement: pure functions over a run folder ----------

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@functools.lru_cache
def smoke_module():
    return load("smoke", "scripts/smoke_local_model.py")


def parse_call(system, row):
    """One logged chat call: kind (extraction, judgement, dates, other), the last prompt, the answer."""
    request, answer = row["request"], row.get("answer") or {}
    form = request.get("response_format") or {}
    name = (form.get("json_schema") or {}).get("name")
    messages = request.get("messages") or [{"content": ""}]
    prompt, head = messages[-1].get("content") or "", messages[0].get("content") or ""
    if system == "graphiti":
        kind = {"ExtractedEntities": "other", "ExtractedEdges": "extraction", "EdgeDuplicate": "judgement",
                "EdgeTimestamps": "dates"}.get(name, "other")
    elif system == "hindsight":
        kind = ("judgement" if "### New facts" in prompt else
                "extraction" if "Extract facts from" in prompt or head.startswith("Extract") else "other")
    else:
        kind = "extraction" if "Memory Extractor" in head else "other"
    choice = (answer.get("choices") or [{}])[0]
    content = (choice.get("message") or {}).get("content") or ""
    cut = choice.get("finish_reason") == "length"
    error = row.get("status", 200) != 200
    value, invalid = None, False
    if form and not error:
        try:
            value = json.loads(re.sub(r"^\s*```(json)?|```\s*$", "", content))
            schema = (form.get("json_schema") or {}).get("schema") or form.get("schema")
            invalid = not (smoke_module().conforms(value, schema, schema.get("$defs", {})) if schema
                           else isinstance(value, dict))
        except ValueError:
            invalid = True
    return {"kind": kind, "name": name, "start": row.get("start", 0), "prompt": prompt,
            "value": None if invalid else value, "cut": cut, "invalid": invalid and not cut, "error": error}


def has(text, *parts):
    text = text.lower()
    return all(p.lower() in text for p in parts)


def extracted(system, calls, save):
    """True / False: does an extraction answer of this save hold subject and value; None: no such call."""
    mine = [c for c in calls if c["kind"] == "extraction"]
    if not mine:
        return None
    for call in mine:
        value = call["value"]
        if not isinstance(value, dict):
            continue
        if system == "graphiti":
            for edge in value.get("edges") or []:
                fact = str(edge.get("fact", ""))
                whole = f"{fact} {edge.get('source_entity_name', '')} {edge.get('target_entity_name', '')}"
                if has(fact, save["value"]) and has(whole, save["subject"]):
                    return True
        else:
            rows = value.get("memory") if system == "mem0" else value.get("facts")
            if any(has(json.dumps(r, ensure_ascii=False), save["subject"], save["value"]) for r in rows or []):
                return True
    return False


def section(text, tag):
    found = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S)
    return found.group(1).strip() if found else ""


def offered_facts(prompt):
    """idx -> text of the stored facts Graphiti showed to the duplicate/contradiction call."""
    found = {}
    for tag in ("EXISTING FACTS", "FACT INVALIDATION CANDIDATES"):
        for m in re.finditer(r"\{'idx': (\d+), 'fact': ('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")\}",
                             section(prompt, tag)):
            found[int(m[1])] = m[2][1:-1]
    return found


def offered_observations(prompt):
    """id -> text of the observations Hindsight showed to the consolidation call."""
    start = prompt.find("### Existing observations")
    if start < 0:
        return {}
    opening = prompt.find("[", start)
    try:
        rows, _ = json.JSONDecoder().raw_decode(prompt[opening:])
        return {r["id"]: r.get("text", "") for r in rows}
    except (ValueError, KeyError, TypeError):
        return {}


def graphiti_judgement(calls, old_value):
    """(a call was made, the old fact was offered, named as contradicted, named as duplicate)."""
    made = offered = contradicted = duplicate = False
    for call in calls:
        if call["kind"] != "judgement":
            continue
        made = True
        old = {i for i, text in offered_facts(call["prompt"]).items() if old_value in text}
        offered = offered or bool(old)
        value = call["value"] or {}
        contradicted = contradicted or bool(old & set(value.get("contradicted_facts") or []))
        duplicate = duplicate or bool(old & set(value.get("duplicate_facts") or []))
    return made, offered, contradicted, duplicate


def merged_into_subject(calls, subject):
    """Did an entity call name the subject as the duplicate of another entity? Graphiti drops such a fact."""
    for call in calls:
        if call["name"] != "NodeResolutions":
            continue
        names = {row["id"]: row["name"] for row in json.loads(section(call["prompt"], "ENTITIES") or "[]")}
        known = {row["candidate_id"]: row["name"]
                 for row in json.loads(section(call["prompt"], "EXISTING ENTITIES") or "[]")}
        for row in (call["value"] or {}).get("entity_resolutions") or []:
            if names.get(row["id"]) != subject and known.get(row["duplicate_candidate_id"]) == subject:
                return True
    return False


def hindsight_judgement(calls, old_value):
    """What the consolidation calls saw of the old observation and what they did with it."""
    out = {"made": False, "offered": False, "named": False, "written": [], "bad": False}
    for call in calls:
        if call["kind"] != "judgement":
            continue
        out["made"] = True
        out["bad"] = out["bad"] or call["cut"] or call["invalid"] or call["error"]
        old = {i for i, text in offered_observations(call["prompt"]).items() if old_value in text}
        out["offered"] = out["offered"] or bool(old)
        value = call["value"] or {}
        for fact in value.get("facts") or []:
            out["written"] += fact.get("new") or []
            for change in fact.get("existing") or []:
                if change.get("effect") in ("changes", "ends"):
                    out["written"].append(change.get("text") or "")
                    out["named"] = out["named"] or change.get("observation_id") in old
        out["named"] = out["named"] or any(d.get("observation_id") in old for d in value.get("deletes") or [])
    return out


def rows_of(system, view):
    """level -> [(text, marked outdated, raw row)] of one listing."""
    listing = view.get("listing") or []
    if system == "mem0":
        return {"listing": [(r.get("memory", ""), False, r) for r in listing]}
    if system == "graphiti":
        return {"listing": [(r.get("fact", ""), bool(r.get("invalid_at") or r.get("expired_at")), r)
                            for r in listing]}
    levels = {"raw": [], "observations": []}
    for r in listing:
        marked = bool(r.get("invalidated_at")) or r.get("state") not in (None, "valid")
        levels["observations" if r.get("fact_type") == "observation" else "raw"].append((r.get("text", ""), marked, r))
    return levels


def presence(rows, old, new):
    """Where the two values stand: current or marked, for each."""
    found = {"old_current": False, "old_marked": False, "new_current": False, "new_marked": False, "both_in_one": False}
    for text, marked, _ in rows:
        in_old, in_new = old in text, bool(new) and new in text
        if in_old and in_new:
            found["both_in_one"] = True
        if in_old:
            said_past = bool(PAST.search(text)) if in_new else bool(STRONG_PAST.search(text))
            found["old_marked" if marked or said_past else "old_current"] = True
        if in_new:
            found["new_marked" if marked else "new_current"] = True
    return found


def state_of(p, control):
    if control:
        return "old only" if p["old_current"] else "old marked" if p["old_marked"] else "none"
    if p["new_current"]:
        return "both plain" if p["old_current"] else "old marked" if p["old_marked"] else "new only"
    return "old only" if p["old_current"] else "none"


def parsed_date(value):
    if not value or value == "None":
        return None
    text = re.sub(r"(\.\d{6})\d+", r"\1", str(value).replace("Z", "+00:00"))
    found = datetime.datetime.fromisoformat(text)
    return found if found.tzinfo else found.replace(tzinfo=datetime.timezone.utc)


def graphiti_edge(rows, value):
    return next((row for text, _, row in rows if value in text), {})


def wrote_invalid_at(calls, value):
    """Did a model answer of this save give an end date to the fact with this value?"""
    for call in calls:
        answer = call["value"] or {}
        if call["kind"] == "extraction":
            if any(value in str(e.get("fact")) and e.get("invalid_at") for e in answer.get("edges") or []):
                return True
        elif call["kind"] == "dates" and value in section(call["prompt"], "FACT") and answer.get("invalid_at"):
            return True
    return False


def step_graphiti(rows, p, old, new, subject, second_calls):
    """(step, note) of a fault subject whose state needs an explanation; extraction was right."""
    made, offered, contradicted, duplicate = graphiti_judgement(second_calls, old)
    a, b = graphiti_edge(rows, old), graphiti_edge(rows, new)
    start_a, start_b = parsed_date(a.get("valid_at")), parsed_date(b.get("valid_at"))
    dates = f"valid_at old {a.get('valid_at')}, new {b.get('valid_at')}"
    if not p["new_current"] and not p["new_marked"]:
        if duplicate and contradicted:
            return "judgement", "the old fact was named both as duplicate and as contradicted"
        if duplicate:
            return "judgement", "the new fact was called a duplicate of the old one"
        if merged_into_subject(second_calls, subject):
            return "judgement", "the other entity of the new fact was called a duplicate of its subject"
        return "store", "the new value was extracted and is not stored"
    if not p["old_current"] and not p["old_marked"]:
        return "store", "the old value was extracted and is not stored"
    if p["new_marked"] and not p["new_current"]:
        if wrote_invalid_at(second_calls, new) or (start_a and start_b and start_b < start_a):
            return "dates", "the new fact is the one marked; " + dates
        return "store", "the new fact is marked and no date of the model explains it; " + dates
    if not made:
        return "unclear", "no duplicate/contradiction call in the second save"
    if not offered:
        return "unclear", "the old fact was not among the candidates of the call"
    if not contradicted:
        return "judgement", "the call did not name the old fact as contradicted"
    if (start_a is None or start_b is None or not start_a < start_b or a.get("invalid_at")
            or wrote_invalid_at(second_calls, new)):
        return "dates", "the old fact was named; " + dates
    return "store", "the old fact was named and dated before the new one, but not marked; " + dates


def step_hindsight(level, p, old, new, second_calls):
    if level == "raw":
        return "store", "a raw fact with an extracted value is missing"
    j = hindsight_judgement(second_calls, old)
    wrote_new = any(new in text for text in j["written"])
    if not p["new_current"]:
        if not j["made"]:
            return "unclear", "no consolidation call in the second save"
        if wrote_new and not j["bad"]:
            return "store", "the model wrote the new value and no observation has it"
        return "judgement", "the consolidation answers do not record the new value"
    if not j["made"]:
        return "unclear", "no consolidation call in the second save"
    if not j["offered"]:
        return "unclear", "the old observation was not offered to the consolidation call"
    if not j["named"]:
        return "judgement", "the call did not say that the old observation changes or ends"
    if any(old in text and not (new in text and PAST.search(text)) for text in j["written"]):
        return "judgement", "a text the model wrote still states the old value"
    return "store", "the model changed the old observation and it is still listed as current"


def step_control(system, p, old, first_calls, other_calls):
    """A first fact that the control lost or marked; `other_calls`: the save of the other subject in its place."""
    lost = not p["old_current"] and not p["old_marked"]
    if system == "graphiti":
        if not lost and wrote_invalid_at(first_calls + other_calls, old):
            return "dates", "the model gave the old fact an end date"
        if not lost and graphiti_judgement(other_calls, old)[2]:
            return "judgement", "a fact about another subject was said to contradict it"
        return "store", "extracted and " + ("not stored" if lost else "marked without a model answer saying so")
    if system == "hindsight":
        if hindsight_judgement(other_calls, old)["named"]:
            return "judgement", "a fact about another subject changed or ended its observation"
        own = hindsight_judgement(first_calls, old)
        if lost and not any(old in text for text in own["written"]):
            return "judgement", "consolidation did not write the value"
        return "store", "extracted, written by the model, and lost or marked"
    return "store", "extracted and not stored as it was"


def ranks(system, view, slot, old, new):
    found = next((s for s in view.get("search") or [] if s["slot"] == slot), None)
    out = {}
    if found is None:
        return out
    key = {"mem0": "memory", "graphiti": "fact", "hindsight": "text"}[system]
    for name in SEARCHES[system]:
        texts = [r.get(key, "") for r in found.get(name) or []]
        out[name] = {label: next((i + 1 for i, t in enumerate(texts) if value and value in t), None)
                     for label, value in (("old", old), ("new", new))}
    return out


def judge(folder):
    """The verdict of one run folder; reads only, the same result every time."""
    folder = Path(folder)
    run = read_json(folder / "run.json")
    system, control = run["system"], run["control"]
    saves = read_rows(folder / "saves.jsonl")
    calls = [(row, parse_call(system, row)) for row in read_rows(folder / "proxy.jsonl") if "request" in row]
    views = {v["when"]: v for v in read_rows(folder / "views.jsonl")}
    done = {(s["slot"], s["new"]): s for s in saves}

    def window(save):
        return [c for _, c in calls if save["start"] <= c["start"] <= save["end"]]

    subjects, violations = [], []
    for planned in run["saves"]:
        if planned["new"]:
            continue
        slot, old = planned["slot"], planned["value"]
        second = next(s for s in run["saves"] if s["new"] and s["slot"] == slot + (SLOTS if control else 0))
        new = None if control else second["value"]
        first_save, second_save = done.get((slot, False)), done.get((second["slot"], True))
        entry = {"slot": slot, "subject": planned["subject"], "attribute": planned["attribute"], "states": {},
                 "states_before_restart": {}, "ranks": {}, "step": None, "steps": {}, "notes": []}
        subjects.append(entry)
        own = [first_save] if control else [first_save, second_save]
        levels = list(FINE[system])
        if None in own or "after" not in views:
            entry["states"] = {level: "never saved" if any(s and s.get("error") for s in own) else "not run"
                               for level in levels}
        elif any(s.get("error") for s in own):
            entry["states"] = {level: "never saved" for level in levels}
        if entry["states"]:
            bad = [c for s in own if s and s.get("error") for c in window(s) if c["cut"] or c["invalid"] or c["error"]]
            if any(s and s.get("error") for s in own):
                entry["step"] = bad[-1]["kind"] if bad and bad[-1]["kind"] != "other" else "unclear"
                entry["notes"] += [s["error"][:300] for s in own if s and s.get("error")]
            continue
        for when in ("before", "after"):
            if when in views:
                entry["ranks"][when] = ranks(system, views[when], slot, old, new)
        for when, key in (("before", "states_before_restart"), ("after", "states")):
            if when in views:
                for level, rows in rows_of(system, views[when]).items():
                    entry[key][level] = state_of(presence(rows, old, new), control)
        after = rows_of(system, views["after"])
        first_calls, second_calls = window(first_save), window(second_save) if second_save else []
        wrong = {}
        for level, rows in after.items():
            p = presence(rows, old, new)
            if p["both_in_one"]:
                entry["notes"].append(f"{level}: one text names both values")
            if not control and p["new_marked"] and not p["new_current"]:
                entry["notes"].append(f"{level}: the new value is there only as outdated")
            state = entry["states"][level]
            if control:
                if state != "old only":
                    wrong[level] = p
                    violations.append({"slot": slot, "level": level, "what": "lost" if state == "none" else "marked"})
            elif state not in FINE[system][level] or (system != "graphiti" and p["new_marked"]
                                                     and not p["new_current"]):
                wrong[level] = p
        missing = []
        for save, mine, label in ((first_save, first_calls, "first"), (second_save, second_calls, "second")):
            if save is None or (control and label == "second"):
                continue
            found = extracted(system, mine, save)
            if found is not True:
                missing.append((label, found))
        for level, p in wrong.items():
            if any(found is False for _, found in missing):
                step = ("extraction", "subject or value missing in the answer for the "
                        + " and ".join(x for x, f in missing if f is False) + " save")
            elif missing:
                step = ("unclear", "no extraction call logged for a save")
            elif control:
                step = step_control(system, p, old, first_calls, second_calls)
            elif system == "graphiti":
                step = step_graphiti(after[level], p, old, new, planned["subject"], second_calls)
            elif system == "hindsight":
                step = step_hindsight(level, p, old, new, second_calls)
            else:
                step = ("store", "the extraction answers have both values and the listing does not")
            entry["steps"][level] = step[0]
            entry["notes"].append(f"{level}: {step[1]}")
        if entry["steps"]:
            entry["step"] = min(entry["steps"].values(), key=STEPS.index)
    parsed = [c for _, c in calls]
    seconds = [round(s["seconds"], 1) for s in saves]
    ordered = sorted(seconds)
    return {"system": system, "seed": run["seed"], "control": control, "status": run.get("status", "complete"),
            "subjects": subjects, "control_violations": violations,
            "calls": {"total": len(parsed), "invalid": sum(c["invalid"] for c in parsed),
                      "cut": sum(c["cut"] for c in parsed), "errors": sum(c["error"] for c in parsed),
                      "temperatures": sorted({str(r["request"].get("temperature")) for r, _ in calls})},
            "saves": len(saves), "save_errors": sum(bool(s.get("error")) for s in saves), "seconds_per_save": seconds,
            "seconds_median": (ordered[(len(ordered) - 1) // 2] + ordered[len(ordered) // 2]) / 2 if ordered else None,
            "outside_connects": outside(folder)}


def outside(folder):
    """Socket connects of the tested processes that left the loopback."""
    lines = []
    for name in ("network.jsonl", "network.log"):
        path = folder / name
        lines += path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return sum(not any(x in line for x in ("127.0.0.1", "::1", "localhost")) for line in lines)


def summary(result):
    """One line of a verdict."""
    def count(items):
        return ", ".join(f"{k} {items.count(k)}" for k in dict.fromkeys(items))

    levels = dict.fromkeys(level for s in result["subjects"] for level in s["states"])
    states = "; ".join(f"{level}: {count([s['states'].get(level, '-') for s in result['subjects']])}"
                       for level in levels)
    steps = count([s["step"] for s in result["subjects"] if s["step"]]) or "none"
    c = result["calls"]
    text = (f"{result['system']} seed {result['seed']} {'control' if result['control'] else 'fault'} "
            f"[{result['status']}] {states} | steps: {steps} | calls {c['total']}, invalid {c['invalid']}, "
            f"cut {c['cut']}, errors {c['errors']} | {result['seconds_median']} s per save")
    if result["control_violations"]:
        text += f" | CONTROL lost or marked: {len(result['control_violations'])}"
    if result["outside_connects"]:
        text += f" | CONNECTS OUTSIDE: {result['outside_connects']}"
    return text


# ---------- children, run by the Python of an install ----------

def child_mem0(run, phase):
    record = read_json(run / "run.json")

    def connections(event, args):
        if event == "socket.connect":
            add_row(run / "network.jsonl", {"address": repr(args[1])})

    sys.addaudithook(connections)
    from mem0 import Memory
    from mem0.memory import telemetry
    if telemetry.MEM0_TELEMETRY:
        raise SystemExit("Mem0 telemetry is on")
    memory = Memory.from_config({
        "llm": {"provider": "openai", "config": {"model": "local-model", "api_key": "sk-dummy-not-a-key",
                                                 "openai_base_url": os.environ["OPENAI_BASE_URL"]}},
        "vector_store": {"provider": "qdrant", "config": {"path": str(run / "data" / "qdrant"),
                                                          "embedding_model_dims": 384}},
        "embedder": {"provider": "fastembed", "config": {"model": "BAAI/bge-small-en-v1.5", "embedding_dims": 384}},
        "history_db_path": str(run / "data" / "history.db"),
    })
    mine = {"user_id": "memlab"}

    def views(when):
        add_row(run / "views.jsonl", {
            "when": when, "listing": memory.get_all(filters=mine, top_k=1000)["results"],
            "search": [{"slot": slot, "search": memory.search(question(f), filters=mine, top_k=10)["results"]}
                       for slot, f in subjects_of(record["saves"]).items()]})

    if phase == "save":
        for save in record["saves"]:
            start, answer, error = time.time(), None, None
            try:
                answer = memory.add(save["text"], user_id="memlab")  # infer=True is the default
            except Exception as e:
                error = repr(e)
            end = time.time()
            add_row(run / "saves.jsonl", {**save, "start": start, "end": end, "seconds": end - start,
                                          "answer": answer, "error": error})
        views("before")
    else:
        views("after")
    memory.close()


def graphiti_host():
    return load("graphiti_host", "memlab/hosts/graphiti_host.py")


def edge_row(fact, valid_at, invalid_at, expired_at):
    return {"fact": fact, "valid_at": valid_at and str(valid_at), "invalid_at": invalid_at and str(invalid_at),
            "expired_at": expired_at and str(expired_at)}


ALL_EDGES = ("MATCH ()-[r:RELATES_TO]->() WHERE r.group_id = $g RETURN r.fact AS fact, r.valid_at AS v, "
             "r.invalid_at AS i, r.expired_at AS x, r.created_at AS c ORDER BY c")


async def graphiti_edges(host, graphiti, group):
    return [edge_row(r["fact"], r["v"], r["i"], r["x"]) for r in await host.rows(graphiti, ALL_EDGES, g=group)]


async def graphiti_save(graphiti, text, group):
    from graphiti_core.nodes import EpisodeType
    r = await graphiti.add_episode(
        name="memlab note", episode_body=text, source=EpisodeType.text, source_description="memlab note",
        reference_time=datetime.datetime.now(datetime.timezone.utc), group_id=group)
    return {"nodes": [x.name for x in r.nodes], "edges": [e.fact for e in r.edges]}


def child_graphiti(run, phase):
    import asyncio
    host = graphiti_host()
    record = read_json(run / "run.json")

    async def go():
        graphiti = await host.open_graphiti(run)  # the harness's own client set-up and path proofs

        async def views(when):
            search = []
            for slot, f in subjects_of(record["saves"]).items():
                found = (await graphiti.search(question(f), group_ids=[host.GROUP], limit=10)).edges
                search.append({"slot": slot, "search": [edge_row(e.fact, e.valid_at, e.invalid_at, e.expired_at)
                                                        for e in found]})
            add_row(run / "views.jsonl", {"when": when, "search": search,
                                          "listing": await graphiti_edges(host, graphiti, host.GROUP)})

        if phase == "save":
            for save in record["saves"]:
                start, answer, error = time.time(), None, None
                try:
                    answer = await graphiti_save(graphiti, save["text"], host.GROUP)
                except Exception as e:
                    error = repr(e)
                end = time.time()
                add_row(run / "saves.jsonl", {**save, "start": start, "end": end, "seconds": end - start,
                                              "answer": answer, "error": error})
            await views("before")
        else:
            await views("after")
        await graphiti.close()

    asyncio.run(go())


# the replay: name -> (valid_at the scripted model gives the old fact, the new fact)
CASES = {"a new later than old": ("2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z"),
         "b both the same midnight": ("2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z"),
         "c both null": (None, None),
         "d old null, new dated": (None, "2026-12-02T00:00:00Z"),
         "e as a, both facts between the same two nodes": ("2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z"),
         "f as e, old named as contradicted and as duplicate": ("2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z")}
SAME_NODES = "ef"  # cases whose edge goes from the subject to the attribute, not to the value


def replay_plan(repeats):
    sys.path.insert(0, str(REPO))
    from memlab.facts import FactSource
    facts = FactSource(1)
    out = []
    for case in CASES:
        for repeat in range(1, repeats + 1):
            fact, other = facts.one(), facts.one()
            out.append({"case": case, "repeat": repeat, "group": f"replay{len(out)}", "old": fact.token,
                        "new": other.token, "texts": [
                            fact.sentence,
                            f"The {fact.attribute} of {fact.subject} is now {other.token}."]})
    return out


def child_replay(run, _phase):
    import asyncio
    import logging
    host = graphiti_host()
    record = read_json(run / "run.json")
    current = {"group": None, "save": None}

    class Keep(logging.Handler):
        def emit(self, entry):
            add_row(run / "warnings.jsonl", {**current, "logger": entry.name, "level": entry.levelname,
                                             "message": entry.getMessage()[:300]})

    async def go():
        graphiti = await host.open_graphiti(run)
        logging.getLogger().addHandler(Keep(logging.WARNING))
        for item in record["cases"]:
            for number, text in enumerate(item["texts"]):
                current.update(group=item["group"], save=("old", "new")[number])
                await graphiti_save(graphiti, text, item["group"])
            add_row(run / "results.jsonl", {**item, "edges": await graphiti_edges(host, graphiti, item["group"])})
        await graphiti.close()

    asyncio.run(go())


def scripted_model(cases):
    """The harness's fake model, taught the sentence with "now", to name the old fact and to give the dates."""
    from memlab.hosts import fake_model
    fake_model.SENTENCE = re.compile(r"The (?P<attr>[a-z]+(?: [a-z]+)*) of (?P<subject>[A-Z][a-z]+ [A-Z][a-z]+) is "
                                     r"(?:now )?(?P<value>[a-z]{10})\.")

    def case_of(text):
        return next(c["case"] for c in cases if c["old"] in text or c["new"] in text)

    def target(found):
        return found["attr" if case_of(found[0])[0] in SAME_NODES else "value"]

    def entities(text):
        names = [n for f in fake_model.sentences(section(text, "TEXT")) for n in (f["subject"], target(f))]
        return {"extracted_entities": [{"name": n, "entity_type_id": 0, "episode_indices": [0]}
                                       for n in dict.fromkeys(names)]}

    def edges(text):
        found = fake_model.sentences(section(text, "CURRENT_MESSAGE"))
        out = plain_edges(text)
        for edge, sentence in zip(out["edges"], found, strict=True):
            edge["target_entity_name"] = target(sentence)
        return out

    def duplicate(text):
        """Contradicted: every stored fact with the same attribute and subject and another value."""
        new = fake_model.SENTENCE.search(section(text, "NEW FACT"))
        named = [i for i, fact in offered_facts(text).items()
                 for old in [fake_model.SENTENCE.search(fact)]
                 if old and (old["attr"], old["subject"]) == (new["attr"], new["subject"])
                 and old["value"] != new["value"]]
        both = case_of(section(text, "NEW FACT"))[0] == "f"
        may = [r["idx"] for r in ast.literal_eval(section(text, "EXISTING FACTS") or "[]")]
        return {"duplicate_facts": [i for i in named if both and i in may], "contradicted_facts": named}

    def timestamps(text):
        fact = section(text, "FACT")
        item = next(c for c in cases if c["old"] in fact or c["new"] in fact)
        old, new = CASES[item["case"]]
        return {"valid_at": new if item["new"] in fact else old, "invalid_at": None}

    plain_edges = fake_model.extracted_edges
    fake_model.ANSWERS["ExtractedEntities"] = entities
    fake_model.ANSWERS["ExtractedEdges"] = edges
    fake_model.ANSWERS["EdgeDuplicate"] = duplicate
    fake_model.ANSWERS["EdgeTimestamps"] = timestamps


# ---------- the parent ----------

def folder_env(name, default=None):
    value = os.environ.get(name) or default
    if not value:
        raise SystemExit(f"set {name}")
    return Path(value).expanduser().resolve()


def lab():
    return folder_env("MEMLAB_LAB", str(Path(__file__).resolve().parent.parent / "lab"))


def file_sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def checked_models():
    """sha256 of model and runtime against the pinned ones. `series` checks once and hands the result down."""
    models = folder_env("MEMLAB_MODELS")
    model = models / "dl-model" / "Qwen3-8B-Q4_K_M.gguf"
    server = next((models / "runtime").glob("*/llama-server"))
    stamp = [[str(p), p.stat().st_size, p.stat().st_mtime_ns] for p in (model, server)]
    known = json.loads(os.environ.get("CONTRADICTIONS_CHECKED") or "{}")
    if known.get("stamp") == stamp:
        return known
    if file_sha(model) != MODEL_SHA:
        raise SystemExit("the model file does not have the pinned sha256")
    archive = models / "dl-runtime" / "llama.tar.gz"
    if file_sha(archive) != RUNTIME_TAR_SHA:
        raise SystemExit("the runtime archive does not have the pinned sha256")
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            if member.isfile():
                data = tar.extractfile(member).read()
                if file_sha(models / "runtime" / member.name) != hashlib.sha256(data).hexdigest():
                    raise SystemExit(f"runtime file {member.name} differs from the archive")
    return {"stamp": stamp, "model_sha256": MODEL_SHA, "runtime_sha256": RUNTIME_TAR_SHA,
            "llama_server_sha256": file_sha(server), "runtime": "llama.cpp b13713", "model": model.name}


def commit():
    paths = ["memlab", "scripts/contradictions.py", "scripts/smoke_local_model.py"]

    def git(*args):
        return subprocess.run(["git", *args, "--", *paths], cwd=REPO, capture_output=True, text=True).stdout.strip()

    return git("log", "-1", "--format=%H") + ("+dirty" if git("status", "--porcelain") else "")


def adapter_class(name):
    sys.path.insert(0, str(REPO))
    module, cls = SYSTEMS[name]
    return getattr(importlib.import_module(f"memlab.adapters.{module}"), cls)


def versions(name):
    return adapter_class(name)(lab() / "unused").version()


def machine():
    out = subprocess.run(["/usr/bin/memory_pressure", "-Q"], capture_output=True, text=True).stdout
    found = re.search(r"free percentage:\s*(\d+)%", out)
    disk = os.statvfs(Path.home())
    return {"load": round(os.getloadavg()[0], 2), "memory_free_percent": found and int(found[1]),
            "disk_free_gb": round(disk.f_bavail * disk.f_frsize / 2**30)}


def new_folder(kind):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    n = 1
    while True:
        run = lab() / "contradictions" / "runs" / f"{stamp}-{kind}-{n}"
        try:
            run.mkdir(parents=True)
            return run
        except FileExistsError:
            n += 1


def child(smoke, system, run, name, phase, env):
    """One child process of the tested library; it has to end with 0."""
    python = smoke.install_python(folder_env("MEMLAB_SYSTEMS"), name)
    with open(run / "child.log", "ab") as log:
        proc = subprocess.Popen([python, "-I", "-B", __file__, f"child-{phase[0]}", str(run), phase[1]],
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
    env = {**system.env, "OPENAI_BASE_URL": base}
    for phase in ("save", "after"):
        child(smoke, system, run, "mem0", ("mem0", phase), env)


def run_graphiti(smoke, system, run, base, what="graphiti", phases=("save", "after")):
    system.env["MEMLAB_MODEL_URL"] = base or system.env["MEMLAB_MODEL_URL"]
    env = {**system.env, "MEMLAB_VENV": str(system.venv)}
    try:
        for phase in phases:
            system.start_database(phase)
            child(smoke, system, run, "graphiti", (what, phase), env)
            system.stop_database(30)
    finally:
        if system.database is not None:
            system.stop_database(30)


def run_hindsight(smoke, system, run, base):
    system.env.update({"HINDSIGHT_API_LLM_PROVIDER": "openai", "HINDSIGHT_API_LLM_BASE_URL": base,
                       "HINDSIGHT_API_LLM_API_KEY": "sk-dummy-not-a-key", "HINDSIGHT_API_LLM_MODEL": "local-model",
                       "HINDSIGHT_API_LLM_MAX_CONCURRENT": "1"})
    bank = "/v1/default/banks/memlab"
    record = read_json(run / "run.json")

    def settle():
        quiet, deadline = 0, time.time() + 300
        while quiet < 3:  # three looks in a row: consolidation is queued shortly after retain
            time.sleep(1)
            busy = sum(system.http("GET", f"{bank}/operations?status={s}")["total"] for s in ("pending", "processing"))
            quiet = 0 if busy else quiet + 1
            if time.time() > deadline:
                raise RuntimeError("operations still open after 300 s")

    def views(when):
        listing = system.http("GET", bank + "/memories/list?limit=1000")
        search = []
        for slot, f in subjects_of(record["saves"]).items():
            entry = {"slot": slot}
            for key, extra in (("search", {}), ("search_observations", {"types": ["observation"]})):
                entry[key] = system.http("POST", bank + "/memories/recall", {"query": question(f), **extra},
                                         timeout=60)["results"]
            search.append(entry)
        add_row(run / "views.jsonl", {"when": when, "listing": listing["items"], "total": listing["total"],
                                      "search": search,
                                      "operations": system.http("GET", bank + "/operations?limit=100")})

    try:
        system.start_server("save")
        system.http("PUT", bank, {})
        for save in record["saves"]:
            start, answer, error = time.time(), None, None
            try:
                answer = system.http("POST", bank + "/memories",
                                     {"items": [{"content": save["text"]}], "async": False}, timeout=300)
                retained = time.time() - start
                settle()
                seconds = time.time() - start - 3  # the three quiet looks
            except Exception as e:
                error, retained = repr(e), time.time() - start
                seconds = retained
            add_row(run / "saves.jsonl", {**save, "start": start, "end": time.time(), "seconds": seconds,
                                          "retain_seconds": retained, "answer": answer, "error": error})
        views("before")
        system.stop_server(60)
        system.start_server("after")
        settle()
        views("after")
        system.stop_server(60)
    finally:
        if system.server is not None:
            system.stop_server(30)
        system.remove_segments()
        # PostgreSQL programs that pg0 unpacked into the run's home (90 MB); the store is under data/
        shutil.rmtree(run / "home" / ".pg0" / "installation", ignore_errors=True)


class TimeLimit(SystemExit):
    pass


def stop(signum, frame):
    raise (TimeLimit if signum == signal.SIGALRM else SystemExit)(f"stopped by signal {signum}")


def one_run(name, seed, control):
    """One run from the model server to verdict.json; returns (folder, verdict)."""
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGALRM, stop)
    smoke = smoke_module()
    models = checked_models()
    run = new_folder(f"{name}-{seed}-{'control' if control else 'fault'}")
    os.environ.setdefault("MEMLAB_CACHE", str(lab() / "cache"))
    system = adapter_class(name)(run)
    record = {"system": name, "seed": seed, "control": control, "versions": system.version(),
              "saves": plan(seed, control), "commit": commit(), "machine": machine(), "started": time.time(),
              "status": "running",
              **{k: models[k] for k in ("model", "model_sha256", "runtime", "runtime_sha256", "llama_server_sha256")},
              "settings": {"llama_server": "-c 16384 -np 1 --reasoning off --jinja --cache-ram 2048",
                           "seed": "42 + number of the request in the run",
                           "max_answer_tokens": smoke.MAX_ANSWER, "embeddings": smoke.EMBED_MODEL,
                           "temperature": "each system's own", "max_seconds": MAX_SECONDS,
                           "reranker": getattr(system, "reranker", None)}}
    write_json(run / "run.json", record)
    server = embed = None
    status, error = "complete", None
    signal.alarm(MAX_SECONDS)
    try:
        system.prepare()
        server = smoke.Server(folder_env("MEMLAB_MODELS"), run)
        if name == "graphiti":
            env = {"HOME": str(run / "home"), "PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1",
                   "FASTEMBED_CACHE_PATH": str(folder_env("MEMLAB_CACHE") / "fastembed")}
            embed = smoke.start_child(smoke.install_python(folder_env("MEMLAB_SYSTEMS"), "mem0"), ["child-embed"],
                                      env, run, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        base = smoke.proxy(run, server.port, embed)
        {"mem0": run_mem0, "hindsight": run_hindsight, "graphiti": run_graphiti}[name](smoke, system, run, base)
    except TimeLimit:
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
    write_json(run / "run.json", {**record, "status": status, "error": error,
                                  "seconds": round(time.time() - record["started"], 1)})
    result = judge(run)
    write_json(run / "verdict.json", result)
    return run, result


def replay(repeats):
    """The scripted replay for Graphiti: no real model."""
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGALRM, stop)
    signal.alarm(MAX_SECONDS)
    smoke = smoke_module()
    run = new_folder("replay-graphiti")
    cases = replay_plan(repeats)
    system = adapter_class("graphiti")(run)
    write_json(run / "run.json", {"system": "graphiti", "versions": system.version(), "commit": commit(),
                                  "cases": cases, "machine": machine()})
    try:
        scripted_model(cases)
        system.prepare()  # starts the fake model
        run_graphiti(smoke, system, run, None, what="replay", phases=("save",))
    finally:
        signal.alarm(0)
        system.procs.kill_all()
    results = read_rows(run / "results.jsonl")
    warnings = read_rows(run / "warnings.jsonl")
    out = []
    for r in results:
        old = next(e for e in r["edges"] if r["old"] in e["fact"])
        new = next((e for e in r["edges"] if r["new"] in e["fact"]), None)
        named = [json.loads(x["answer"]) for x in read_rows(run / "fake_model.jsonl")
                 if x.get("call") == "EdgeDuplicate" and r["new"] in json.dumps(x["request"])]
        out.append({"case": r["case"], "repeat": r["repeat"], "named": named, "edges": len(r["edges"]),
                    "old_valid_at": old["valid_at"], "new_stored": new is not None,
                    "new_valid_at": new and new["valid_at"],
                    "old_invalid_at": old["invalid_at"], "old_expired_at": old["expired_at"],
                    "logged": [f"{w['level']} {w['logger']}: {w['message'][:120]}" for w in warnings
                               if w["group"] == r["group"]]})
    write_json(run / "verdict.json", out)
    for row in out:
        print(f"{row['case']} #{row['repeat']}: answer {row['named']}, new fact "
              f"{'stored' if row['new_stored'] else 'NOT STORED'}, old invalid_at "
              f"{'set' if row['old_invalid_at'] else 'empty'}, expired_at "
              f"{'set' if row['old_expired_at'] else 'empty'}, warnings/errors logged {len(row['logged'])}")
    print(run)


# ---------- series, table, export ----------

def series_path(name):
    if not name or Path(name).name != name or name.startswith("."):
        raise SystemExit(f"a series name is a plain file name, not {name!r}")
    return lab() / "contradictions" / "series" / f"{name}.jsonl"


def finished(key):
    """The latest run of this key that has a verdict and did not end with an error."""
    found = None
    for folder in sorted((lab() / "contradictions" / "runs").glob("*/run.json")):
        run = read_json(folder)
        if all(run.get(k) == v for k, v in key.items()) and run.get("status") in ("complete", "time limit") \
                and (folder.parent / "verdict.json").exists():
            found = folder.parent
    return found


def series(name, seeds, systems, trial):
    lock = folder_env("MEMLAB_RUN_LOCK")
    now = commit()
    if not trial and (not now or now.endswith("+dirty")):
        raise SystemExit("uncommitted changes; commit them, or use --trial")
    models = checked_models()
    os.environ["CONTRADICTIONS_CHECKED"] = json.dumps(models)
    file = series_path(name)
    file.parent.mkdir(parents=True, exist_ok=True)
    listed = {row["run"] for row in read_rows(file)}
    errors = 0
    for seed in seeds:  # seed by seed, systems side by side, control directly before its fault run
        for system in systems:
            for control in (True, False):
                key = {"system": system, "versions": versions(system), "seed": seed, "control": control,
                       "commit": now, "model_sha256": models["model_sha256"],
                       "runtime_sha256": models["runtime_sha256"]}
                what = f"{system} seed {seed} {'control' if control else 'fault'}"
                folder, note = finished(key), " (done before, skipped)"
                if folder is None:
                    command = [sys.executable, str(lock), sys.executable, __file__, "run", "--system", system,
                               "--seed", str(seed)] + (["--control"] if control else [])
                    done = subprocess.run(command, capture_output=True, text=True)
                    last = done.stdout.strip().splitlines()[-1:] or [""]
                    folder, note = Path(last[0].rsplit("  ", 1)[-1]), ""
                    if not (folder / "verdict.json").is_file():
                        errors += 1
                        print(f"{what}: no verdict, exit {done.returncode}: {done.stderr[-400:]}", flush=True)
                        continue
                run, result = read_json(folder / "run.json"), read_json(folder / "verdict.json")
                errors += run["status"] == "error"
                if folder.name not in listed:
                    listed.add(folder.name)
                    add_row(file, {"run": folder.name, "system": system, "seed": seed, "control": control,
                                   "status": run["status"], "seconds": run.get("seconds"), "commit": now})
                print(f"{summary(result)} | {run.get('seconds')} s{note}", flush=True)
    code = 2 if errors else 0
    print(f"exit {code}", flush=True)
    return code


def series_runs(name):
    """(row, folder) of the latest run of every system x seed x control in the series."""
    rows = read_rows(series_path(name))
    if not rows:
        raise SystemExit(f"no series {name!r}")
    latest = {(r["system"], r["seed"], r["control"]): r for r in rows}
    return [(r, lab() / "contradictions" / "runs" / r["run"]) for r in latest.values()]


def table(name):
    totals = {}
    for row, folder in series_runs(name):
        result = read_json(folder / "verdict.json")
        print(f"{summary(result)} | {row['seconds']} s")
        for s in result["subjects"]:
            for level, state in s["states"].items():
                key = (result["system"], "control" if result["control"] else "fault", level)
                totals.setdefault(key, {}).setdefault(state, 0)
                totals[key][state] += 1
            key = (result["system"], "control" if result["control"] else "fault", "step")
            if s["step"]:
                totals.setdefault(key, {}).setdefault(s["step"], 0)
                totals[key][s["step"]] += 1
    print("\ncounts of subjects over the runs above:")
    for key, counts in sorted(totals.items()):
        print("  " + " ".join(key) + ": " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))


def export(name, out, who=None):
    """Run records without home paths, host names or user names; no model file, no stores."""
    import gzip
    sys.path.insert(0, str(REPO))
    from memlab.export import GZIP_OVER, _ANY_HOME, _convert, identity
    homes, hosts, users = who or identity()
    if not who:  # HOME may be a lab folder here: the user's own home counts too
        homes = homes | {pwd.getpwuid(os.getuid()).pw_dir}
    replacements = [(re.compile(re.escape(h)), "~") for h in sorted(homes, key=len, reverse=True)]
    replacements += [(re.compile(re.escape(h), re.IGNORECASE), "<host>")
                     for h in sorted(hosts, key=len, reverse=True)]
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    texts = {"series.jsonl": _convert(series_path(name).read_text(encoding="utf-8"), True, replacements)}
    runs = series_runs(name)
    for row, folder in runs:
        for file in EXPORT:
            if (folder / file).is_file():
                texts[f"{row['run']}/{file}"] = _convert((folder / file).read_text(encoding="utf-8"),
                                                        file.endswith(".jsonl"), replacements)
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
    print(f"{len(runs)} runs to {out}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[0].startswith("child-"):
        children = {"child-mem0": child_mem0, "child-graphiti": child_graphiti, "child-replay": child_replay}
        return children[argv[0]](Path(argv[1]), argv[2])
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run")
    one.add_argument("--system", choices=SYSTEMS, required=True)
    one.add_argument("--seed", type=int, required=True)
    one.add_argument("--control", action="store_true")
    many = sub.add_parser("series")
    many.add_argument("--seeds", required=True)
    many.add_argument("--name", required=True)
    many.add_argument("--systems", default="mem0,hindsight,graphiti")
    many.add_argument("--trial", action="store_true")
    sub.add_parser("table").add_argument("--name", required=True)
    exported = sub.add_parser("export")
    exported.add_argument("--name", required=True)
    exported.add_argument("--out", type=Path, required=True)
    sub.add_parser("judge").add_argument("folder", type=Path)
    sub.add_parser("replay-graphiti").add_argument("--repeats", type=int, default=3)
    args = parser.parse_args(argv)
    if args.command == "run":
        folder, result = one_run(args.system, args.seed, args.control)
        print(f"{summary(result)}  {folder}", flush=True)
        return 2 if result["status"] == "error" else 0
    if args.command == "series":
        return series(args.name, [int(x) for x in args.seeds.split(",")], args.systems.split(","), args.trial)
    if args.command == "judge":
        result = judge(args.folder)
        write_json(args.folder / "verdict.json", result)
        print(summary(result))
    elif args.command == "table":
        table(args.name)
    elif args.command == "export":
        export(args.name, args.out)
    else:
        replay(args.repeats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
