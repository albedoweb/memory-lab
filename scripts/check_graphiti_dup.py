"""Independent check: one old fact named by the dedupe call as duplicate AND contradicted (graphiti-core 1.0.1).

No model. Own scripted endpoint and own data; from the harness only the adapter that starts Neo4j.
    MEMLAB_SYSTEMS=<systems folder> MEMLAB_LAB=<own lab> python3.12 one_run.py python3.12 scripts/check_graphiti_dup.py
The child (--child RUN_DIR) runs under the Python of the Graphiti install, with stock Graphiti() and its default
clients, or with OpenAIGenericClient; only the endpoint is replaced.
"""
import ast
import asyncio
import base64
import hashlib
import json
import logging
import math
import os
import re
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TIER = ("The support tier of Northwind Freight is Silver.", "The support tier of Northwind Freight is now Gold.")
JOB = ("Dana Reyes works at Northwind Freight as a software engineer.",
       "Dana Reyes works at Northwind Freight as a senior software engineer.")
# sentence -> (source entity, target entity)
ATTRIBUTE = {s: ("Northwind Freight", "support tier") for s in TIER}
VALUE = {TIER[0]: ("Northwind Freight", "Silver"), TIER[1]: ("Northwind Freight", "Gold")}
EMPLOYER = {s: ("Dana Reyes", "Northwind Freight") for s in JOB}
# name -> (sentences, endpoints, what the scripted dedupe answer names the old fact as, second save by bulk)
CASES = {
    "control-contradicted": (TIER, ATTRIBUTE, "contradicted", False),
    "both": (TIER, ATTRIBUTE, "both", False),
    "duplicate-only": (TIER, ATTRIBUTE, "duplicate", False),
    "job-control": (JOB, EMPLOYER, "contradicted", False),
    "job-both": (JOB, EMPLOYER, "both", False),
    "value-nodes-both": (TIER, VALUE, "both", False),
    "bulk-both": (TIER, ATTRIBUTE, "both", True),
}
DAYS = (datetime(2026, 11, 2, 9, 30, tzinfo=timezone.utc), datetime(2026, 11, 20, 14, 5, tzinfo=timezone.utc))
CURRENT = {}  # the case and save in progress
CALLS = []


def section(text, tag):
    found = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", text, re.S)
    return found.group(1) if found else ""


def listed(text, tag):
    raw = section(text, tag)
    try:
        return json.loads(raw or "[]")
    except ValueError:
        return ast.literal_eval(raw)


def answer(name, prompt):
    sentences, ends, mode, _ = CASES[CURRENT["case"]]
    new = sentences[CURRENT["save"]]
    if name == "ExtractedEntities":
        return {"extracted_entities": [{"name": n, "entity_type_id": 0, "episode_indices": [0]} for n in ends[new]]}
    if name == "ExtractedEdges":
        return {"edges": [{"source_entity_name": ends[new][0], "target_entity_name": ends[new][1],
                           "relation_type": "HAS_VALUE", "fact": new, "episode_indices": [0],
                           "valid_at": DAYS[CURRENT["save"]].isoformat(), "invalid_at": None}]}
    if name == "CombinedExtraction":  # the bulk path asks for both at once
        return {**answer("ExtractedEntities", prompt), **answer("ExtractedEdges", prompt)}
    if name == "BatchEdgeTimestamps":
        return {"timestamps": [{"valid_at": DAYS[CURRENT["save"]].isoformat(), "invalid_at": None}]}
    if name == "NodeResolutions":
        old = {r["name"].lower(): r["candidate_id"] for r in listed(prompt, "EXISTING ENTITIES")}
        return {"entity_resolutions": [{"id": r["id"], "name": r["name"],
                                        "duplicate_candidate_id": old.get(r["name"].lower(), -1)}
                                       for r in listed(prompt, "ENTITIES")]}
    if name == "EdgeDuplicate":
        existing = listed(prompt, "EXISTING FACTS")
        others = listed(prompt, "FACT INVALIDATION CANDIDATES")
        old = [r["idx"] for r in existing + others if r["fact"] == sentences[0]]
        pair = [r["idx"] for r in existing if r["fact"] == sentences[0]]
        out = {"duplicate_facts": [] if mode == "contradicted" else old,
               "contradicted_facts": [] if mode == "duplicate" else old}
        CALLS[-1].update(existing=len(existing), candidates=len(others), old_is_existing=bool(pair), answer=out)
        return out
    if name == "SummarizedEntities":  # a helpful model: every entity gets the current sentence in its summary
        return {"summaries": [{"name": r["name"], "summary": f"{r.get('summary') or ''} {new}".strip()}
                              for r in listed(prompt, "ENTITIES")]}
    if name == "EdgeTimestamps":
        return {"valid_at": DAYS[CURRENT["save"]].isoformat(), "invalid_at": None}
    raise ValueError(f"unexpected call {name}")


def vector(text):
    out = [0.0] * 1024
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        d = hashlib.sha256(word.encode()).digest()
        out[int.from_bytes(d[:4], "big") % 1024] += 1.0
    norm = math.sqrt(sum(v * v for v in out)) or 1.0
    return [v / norm for v in out]


class Endpoint(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        try:
            reply, status = self.reply(body), 200
        except Exception as e:
            reply, status = {"error": {"message": repr(e)}}, 400
            CALLS.append({**CURRENT, "error": repr(e), "path": self.path})
        data = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def reply(self, body):
        if self.path.endswith("/embeddings"):
            texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
            rows = [vector(t) for t in texts]
            if body.get("encoding_format") == "base64":
                rows = [base64.b64encode(struct.pack("<1024f", *v)).decode() for v in rows]
            return {"object": "list", "model": body["model"], "usage": {"prompt_tokens": 0, "total_tokens": 0},
                    "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(rows)]}
        responses = self.path.endswith("/responses")
        messages = body["input"] if responses else body["messages"]
        name = body["text"]["format"]["name"] if responses else body["response_format"]["json_schema"]["name"]
        CALLS.append({**CURRENT, "call": name, "api": self.path, "model": body["model"]})
        text = json.dumps(answer(name, messages[-1]["content"]))
        if responses:
            return {"id": "r", "object": "response", "created_at": 0, "model": body["model"], "status": "completed",
                    "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
                    "output": [{"id": "m", "type": "message", "role": "assistant", "status": "completed",
                                "content": [{"type": "output_text", "text": text, "annotations": []}]}]}
        return {"id": "c", "object": "chat.completion", "created": 0, "model": body["model"],
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}]}

    def log_message(self, *args):
        pass


async def child(run):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/v1"
    os.environ.update(OPENAI_API_KEY="sk-dummy", OPENAI_BASE_URL=url)

    import graphiti_core
    from graphiti_core import Graphiti
    from graphiti_core.driver.neo4j_driver import Neo4jDriver
    from graphiti_core.llm_client import LLMConfig, LLMRuntime, LLMTransport
    from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
    from graphiti_core.nodes import EpisodeType
    from graphiti_core.telemetry.telemetry import is_telemetry_enabled
    from graphiti_core.utils.bulk_utils import RawEpisode
    assert not is_telemetry_enabled()

    logged = []

    class Keep(logging.Handler):
        def emit(self, entry):
            message = entry.getMessage()
            if not entry.name.startswith("neo4j") and "EquivalentSchemaRule" not in message:
                logged.append({**CURRENT, "logger": entry.name, "level": entry.levelname, "message": message[:200]})

    logging.getLogger().addHandler(Keep(logging.WARNING))
    results = []
    for client in ("default", "generic"):
        driver = Neo4jDriver(os.environ["MEMLAB_BOLT"], None, None)
        if client == "default":
            graphiti = Graphiti(graph_driver=driver)
        else:
            config = LLMConfig(api_key="sk-dummy", base_url=url, model="scripted")
            graphiti = Graphiti(graph_driver=driver, llm_runtime=LLMRuntime(
                model=LLMTransport(OpenAIGenericClient(config=config)).model("scripted")))
        await graphiti.build_indices_and_constraints()
        for case, (sentences, _, _, bulk) in CASES.items():
            group = f"{client}-{case}"
            episodes, returned = [], []
            for number, text in enumerate(sentences):
                CURRENT.update(client=client, case=case, save=number)
                common = dict(name=f"note {number}", source_description="note", group_id=group)
                if bulk and number:
                    out = await graphiti.add_episode_bulk(
                        [RawEpisode(name="note", content=text, source=EpisodeType.text,
                                    source_description="note", reference_time=DAYS[number])], group_id=group)
                    episodes += [e.uuid for e in out.episodes]
                else:
                    out = await graphiti.add_episode(episode_body=text, source=EpisodeType.text,
                                                     reference_time=DAYS[number], **common)
                    episodes.append(out.episode.uuid)
                returned.append([e.fact for e in out.edges])
            question = sentences[0].rsplit(" is ", 1)[0] if " is " in sentences[0] else "Dana Reyes job title"

            def dated(edge):
                return {"fact": edge.fact, "valid_at": str(edge.valid_at), "invalid_at": str(edge.invalid_at),
                        "expired_at_set": edge.expired_at is not None,
                        "episodes": [episodes.index(u) for u in edge.episodes]}

            plain = await graphiti.search(question, group_ids=[group])
            wide = await graphiti.search(question, group_ids=[group], scope=["edges", "nodes", "episodes"])
            results.append({"client": client, "case": case, "add_episode_returned_edges": returned,
                            "search_default": [dated(e) for e in plain.edges],
                            "node_summaries": {n.name: n.summary for n in wide.nodes},
                            "episodes_found": [e.content for e in wide.episodes]})
        await graphiti.close()
    for name, rows in (("results", results), ("calls", CALLS), ("logged", logged)):
        (run / f"{name}.json").write_text(json.dumps(rows, indent=1))
    print(json.dumps({"graphiti": str(graphiti_core.__file__).split("site-packages/")[-1]}))
    server.shutdown()


def main():
    sys.path.insert(0, str(REPO))
    from memlab.adapters.graphiti import Graphiti
    run = Path(os.environ["MEMLAB_LAB"]).resolve() / f"check-dup-{int(time.time())}"
    system = Graphiti(run)
    system.prepare()
    try:
        system.start_database("check")
        code = subprocess.run([str(system.venv / "bin" / "python"), "-I", "-B", __file__, "--child", str(run)],
                              env=system.env, cwd=run, timeout=200).returncode
    finally:
        if system.database is not None:
            system.stop_database(60)
    if code:
        raise SystemExit(code)
    for row in json.loads((run / "results.json").read_text()):
        print(json.dumps(row))
    calls = json.loads((run / "calls.json").read_text())
    print("errors:", [c for c in calls if "error" in c])
    for c in calls:
        if c.get("call") == "EdgeDuplicate" or (c.get("call") == "SummarizedEntities" and c["save"] == 1):
            print(json.dumps(c))
    print("apis:", sorted({(c["client"], c["api"], c["model"]) for c in calls if "api" in c}))
    for row in json.loads((run / "logged.json").read_text()):
        print("LOG", json.dumps(row))
    print("run folder:", run.name)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        asyncio.run(child(Path(sys.argv[2])))
    else:
        main()
