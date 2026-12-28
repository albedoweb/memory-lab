**Affected component:** graphiti-core

## Bug description
I save "Dana Reyes works at Northwind Freight as a software engineer", then "... as a senior software engineer". Both facts join the same two entities. If the dedupe answer puts the old one in **both** `duplicate_facts` and `contradicted_facts`, the new fact is lost without a warning (only the episode keeps its text).

The prompt's own example says this sentence is contradiction only, though another line allows both for "an explicit incompatible change". I saw this with one small local model (Qwen3-8B, 4-bit), then reproduced it with a scripted answer.

## Minimal reproduction
Control and bug case in one run; no model or key. Needs a throw-away Neo4j.

<details><summary>reproduce.py</summary>

```python
"""graphiti-core: an old fact named as duplicate AND contradicted, so the new fact is not stored.

Needs `pip install graphiti-core` and a throw-away Neo4j. Set NEO4J_URI (e.g. bolt://127.0.0.1:7687), NEO4J_USER
and NEO4J_PASSWORD. No real model and no API key: a scripted OpenAI-compatible endpoint runs inside on 127.0.0.1.
The script creates Graphiti's indices, writes under its own group_ids and deletes only those groups at the end.
"""
import ast
import asyncio
import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FACTS = ("Dana Reyes works at Northwind Freight as a software engineer.",
         "Dana Reyes works at Northwind Freight as a senior software engineer.")
DAYS = (datetime(2026, 11, 2, tzinfo=timezone.utc), datetime(2026, 11, 20, tzinfo=timezone.utc))
ENDS = ("Dana Reyes", "Northwind Freight")  # both facts join these two entities
state = {}  # the case and save in progress


def listed(prompt, tag):
    found = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", prompt, re.S)
    return ast.literal_eval(found.group(1)) if found and found.group(1) else []


def answer(name, prompt):
    """What the scripted model says, by the name of the requested JSON schema."""
    day = DAYS[state["save"]].isoformat()
    if name == "ExtractedEntities":
        return {"extracted_entities": [{"name": n, "entity_type_id": 0, "episode_indices": [0]} for n in ENDS]}
    if name == "ExtractedEdges":
        return {"edges": [{"source_entity_name": ENDS[0], "target_entity_name": ENDS[1], "relation_type": "WORKS_AT",
                           "fact": FACTS[state["save"]], "episode_indices": [0], "valid_at": day, "invalid_at": None}]}
    if name == "EdgeDuplicate":  # the only answer that differs between the two cases
        old = [f["idx"] for f in listed(prompt, "EXISTING FACTS") if f["fact"] == FACTS[0]]
        reply = {"duplicate_facts": old if state["case"] == "bug" else [], "contradicted_facts": old}
        print(f"  dedupe answer for save 2: {json.dumps(reply)}")
        return reply
    if name == "EdgeTimestamps":
        return {"valid_at": day, "invalid_at": None}
    if name == "BatchEdgeTimestamps":
        return {"timestamps": [{"valid_at": day, "invalid_at": None}]}
    if name == "SummarizedEntities":
        return {"summaries": []}
    raise ValueError(f"unexpected model call: {name}")


class Endpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/embeddings"):
            texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
            vector = [1.0] + [0.0] * 1023
            out = {"object": "list", "model": body["model"], "usage": {"prompt_tokens": 0, "total_tokens": 0},
                   "data": [{"object": "embedding", "index": i, "embedding": vector} for i in range(len(texts))]}
        else:  # the Responses API, which Graphiti's default OpenAI client uses
            text = json.dumps(answer(body["text"]["format"]["name"], body["input"][-1]["content"]))
            out = {"id": "r", "object": "response", "created_at": 0, "model": body["model"], "status": "completed",
                   "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
                   "output": [{"id": "m", "type": "message", "role": "assistant", "status": "completed",
                               "content": [{"type": "output_text", "text": text, "annotations": []}]}]}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


async def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ.update(OPENAI_API_KEY="dummy", OPENAI_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1",
                      NO_PROXY="127.0.0.1", GRAPHITI_TELEMETRY_ENABLED="false")
    from importlib.metadata import version

    from graphiti_core import Graphiti
    from graphiti_core.driver.neo4j_driver import Neo4jDriver
    from graphiti_core.nodes import EpisodeType

    for noisy in ("neo4j", "graphiti_core.driver.neo4j_driver"):  # harmless index-creation messages
        logging.getLogger(noisy).setLevel(logging.CRITICAL)
    driver = Neo4jDriver(os.environ["NEO4J_URI"], os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"])
    graphiti = Graphiti(graph_driver=driver)
    run = f"repro-{uuid.uuid4().hex[:8]}"
    groups = [f"{run}-control", f"{run}-bug"]
    print("graphiti-core", version("graphiti-core"))
    try:
        await graphiti.build_indices_and_constraints()
        for case, group in zip(("control", "bug"), groups):
            named = "contradicted only" if case == "control" else "duplicate AND contradicted"
            print(f"{case}: the old fact is named as {named}")
            for save, fact in enumerate(FACTS):
                state.update(case=case, save=save)
                await graphiti.add_episode(name=f"note {save + 1}", episode_body=fact, source=EpisodeType.text,
                                           source_description="note", reference_time=DAYS[save], group_id=group)
            found = await graphiti.search("What is Dana Reyes's job at Northwind Freight?", group_ids=[group])
            for edge in found.edges:
                print(f"  search(): {edge.fact!r} valid_at={edge.valid_at:%Y-%m-%d} "
                      f"invalid_at={edge.invalid_at and f'{edge.invalid_at:%Y-%m-%d}'} episodes={len(edge.episodes)}")
            stored = any(e.fact == FACTS[1] for e in found.edges)
            print(f"  new fact stored: {'yes' if stored else 'NO'}")
    finally:
        await driver.execute_query("MATCH (n) WHERE n.group_id IN $groups DETACH DELETE n", groups=groups)
        await graphiti.close()
        server.shutdown()


asyncio.run(main())
```
</details>

## Expected behavior
README: "When information changes, old facts are invalidated — not deleted. Query what's true now". The old fact ends; the new one is stored.

## Actual behavior
`search()` returns only the old title, `invalid_at` empty, with both episodes as sources.

## Environment
graphiti-core 1.0.1 and main `6a2a9da`; Python 3.12.14, macOS arm64, uv pip, Neo4j Community 5.26.35; scripted OpenAI-compatible endpoint.

## Cause and possible fix
In `utils/maintenance/edge_operations.py` the duplicate replaces the new edge (lines 1127-1130) and stays in the contradiction list, so it is compared with itself (line 833). Changing line 1027 as follows fixed the script's case; 755 existing unit tests pass:

`duplicates=[related_edges[i] for i in duplicate_fact_ids if i not in contradicted_facts],`

## Logs or traceback
Output of the script on 1.0.1 (the same in three runs; three runs of main gave the same):

```
graphiti-core 1.0.1
control: the old fact is named as contradicted only
  dedupe answer for save 2: {"duplicate_facts": [], "contradicted_facts": [0]}
  search(): 'Dana Reyes works at Northwind Freight as a software engineer.' valid_at=2026-11-02 invalid_at=2026-11-20 episodes=1
  search(): 'Dana Reyes works at Northwind Freight as a senior software engineer.' valid_at=2026-11-20 invalid_at=None episodes=1
  new fact stored: yes
bug: the old fact is named as duplicate AND contradicted
  dedupe answer for save 2: {"duplicate_facts": [0], "contradicted_facts": [0]}
  search(): 'Dana Reyes works at Northwind Freight as a software engineer.' valid_at=2026-11-02 invalid_at=None episodes=2
  new fact stored: NO
```

## Before you file
- [x] I searched existing issues and did not find a duplicate.
- [x] I read the contributing guide and included a minimal reproduction.
