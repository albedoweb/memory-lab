"""Host process of Graphiti (graphiti-core) on Neo4j (JSON lines on stdio): graphiti_host.py RUN_DIR.

Run by the Python of the Graphiti install with -I, so it imports nothing from memlab. The database and the fake model
are already running (MEMLAB_BOLT, MEMLAB_MODEL_URL). Configuration and reasons: docs/adapters/graphiti.md.
"""
import asyncio
import inspect
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

GROUP = "memlab"
MODEL = "memlab-fake"
KEY = "sk-dummy-not-a-key"

# What is left of an interrupted add_episode: each query counts one kind of half.
CENSUS = {
    "episodes": "MATCH (e:Episodic) RETURN count(e) AS n",
    "entities": "MATCH (x:Entity) RETURN count(x) AS n",
    "facts": "MATCH ()-[r:RELATES_TO]->() RETURN count(r) AS n",
    "episodes_without_entities": "MATCH (e:Episodic) WHERE NOT (e)-[:MENTIONS]->() RETURN count(e) AS n",
    "episodes_without_facts": "MATCH (e:Episodic) WHERE size(coalesce(e.entity_edges, [])) = 0 RETURN count(e) AS n",
    "entities_without_episode": "MATCH (x:Entity) WHERE NOT ()-[:MENTIONS]->(x) RETURN count(x) AS n",
    "facts_without_episode": "MATCH ()-[r:RELATES_TO]->() WHERE none(u IN r.episodes WHERE "
                             "EXISTS { MATCH (e:Episodic {uuid: u}) }) RETURN count(r) AS n",
}


def inside(root, name, path):
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(root):
        raise SystemExit(f"refusing to start: {name} {resolved} is outside {root}")
    print(f"path {name}: {resolved}", file=sys.stderr, flush=True)
    return str(resolved)


def note(run, filename, record):
    with open(run / filename, "a", encoding="utf-8") as f:
        f.write(json.dumps({"pid": os.getpid(), **record}) + "\n")


async def rows(graphiti, query, **params):
    result = await graphiti.driver.execute_query(query, params=params)
    return [record.data() for record in result.records]


async def open_graphiti(run):
    install = Path(os.environ["MEMLAB_INSTALL"]).resolve()
    inside(run, "HOME", os.environ["HOME"])
    inside(run, "TMPDIR", os.environ["TMPDIR"])

    def connections(event, args):  # every socket connect of any library, recorded
        if event == "socket.connect":
            note(run, "network.jsonl", {"address": repr(args[1])})

    sys.addaudithook(connections)

    import graphiti_core
    from graphiti_core import Graphiti
    from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient
    from graphiti_core.driver.neo4j_driver import Neo4jDriver
    from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
    from graphiti_core.llm_client import LLMConfig, LLMRuntime, LLMTransport
    from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
    from graphiti_core.telemetry.telemetry import is_telemetry_enabled

    inside(Path(os.environ["MEMLAB_VENV"]).resolve(), "graphiti_core", graphiti_core.__file__)
    if is_telemetry_enabled():
        raise SystemExit("refusing to start: Graphiti telemetry is on")

    url = os.environ["MEMLAB_MODEL_URL"]
    config = LLMConfig(api_key=KEY, base_url=url, model=MODEL)
    client = OpenAIGenericClient(config=config)
    graphiti = Graphiti(
        graph_driver=Neo4jDriver(os.environ["MEMLAB_BOLT"], None, None),
        llm_runtime=LLMRuntime(model=LLMTransport(client).model(MODEL)),
        embedder=OpenAIEmbedder(config=OpenAIEmbedderConfig(api_key=KEY, base_url=url, embedding_model=MODEL)),
        cross_encoder=OpenAIRerankerClient(config=config),
    )
    await graphiti.build_indices_and_constraints()  # the documented first step

    # the server's own word on where it writes: its data in the run folder, nothing outside run folder and install
    seen = {}
    for row in await rows(graphiti, "SHOW SETTINGS YIELD name, value WHERE name STARTS WITH 'server.directories.' "
                                    "RETURN name, value"):
        name, value = row["name"], row["value"]
        if value is None:
            continue
        path = Path(value).resolve()
        if name.endswith((".lib", ".neo4j_home", ".licenses", ".certificates")):
            seen[name] = inside(install, name, path)
        else:
            seen[name] = inside(run, name, path)
    for name in ("data", "logs", "run", "transaction.logs.root"):
        if f"server.directories.{name}" not in seen:
            raise SystemExit(f"refusing to start: Neo4j does not tell server.directories.{name}")
    return graphiti


async def census(graphiti, run, when):
    note(run, "census.jsonl", {"when": when, **{k: (await rows(graphiti, q))[0]["n"] for k, q in CENSUS.items()}})


async def handle(graphiti, run, request):
    from graphiti_core.nodes import EpisodeType
    from graphiti_core.search import search_config
    SearchMethod = getattr(search_config, "SearchMethod", None)  # 1.x

    op = request["op"]
    if op == "save":
        result = await graphiti.add_episode(
            name="memlab note", episode_body=request["text"], source=EpisodeType.text,
            source_description="memlab note", reference_time=datetime.now(timezone.utc), group_id=GROUP)
        return {"id": result.episode.uuid,
                "answer": {"episode_uuid": result.episode.uuid, "nodes": [n.name for n in result.nodes],
                           "edges": [e.fact for e in result.edges]}}
    if op == "delete":
        await graphiti.remove_episode(request["record"], GROUP)
        return {"id": request["record"], "answer": None}
    if op in ("search", "search_meaning"):
        if "limit" in inspect.signature(graphiti.search).parameters:  # 1.x
            only = {"search_methods": [SearchMethod.cosine_similarity]} if op == "search_meaning" else {}
            found = (await graphiti.search(request["query"], group_ids=[GROUP], limit=request["k"], **only)).edges
        elif op == "search":  # 0.x (test 6): the same hybrid BM25 + cosine with RRF, a list of edges
            found = await graphiti.search(request["query"], group_ids=[GROUP], num_results=request["k"])
        else:
            from graphiti_core.search.search_config import EdgeSearchConfig, EdgeSearchMethod, SearchConfig
            config = SearchConfig(limit=request["k"], edge_config=EdgeSearchConfig(
                search_methods=[EdgeSearchMethod.cosine_similarity]))
            found = (await graphiti.search_(request["query"], config=config, group_ids=[GROUP])).edges
        return [edge.fact for edge in found]
    if op == "listing":
        token = request["token"]
        episodes = await graphiti.nodes.episode.get_by_group_ids([GROUP])
        count = sum(token in episode.content for episode in episodes)
        facts = await rows(graphiti, "MATCH ()-[r:RELATES_TO]->() WHERE r.fact CONTAINS $t "
                                     "RETURN size(r.episodes) AS episodes", t=token)
        entities = await rows(graphiti, "MATCH (x:Entity {name: $t}) RETURN count(x) AS n", t=token)
        note(run, "graph.jsonl", {"token": token, "episodes": count, "facts": len(facts),
                                  "episodes_per_fact": [f["episodes"] for f in facts], "entities": entities[0]["n"]})
        return count
    if op == "settle":
        return "no-op"  # add_episode and remove_episode do all their work before they return
    raise ValueError(f"unknown operation {op}")


def main(run_dir):
    # Libraries may print; the protocol keeps the real stdout to itself.
    protocol = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    def send(message):
        protocol.write(json.dumps(message) + "\n")
        protocol.flush()

    run = Path(run_dir).resolve()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    graphiti = loop.run_until_complete(open_graphiti(run))
    loop.run_until_complete(census(graphiti, run, "start"))
    send({"ready": True})
    for line in sys.stdin:
        request = json.loads(line)
        if request["op"] == "close":
            loop.run_until_complete(census(graphiti, run, "close"))
            loop.run_until_complete(graphiti.close())
            return
        try:
            result = loop.run_until_complete(handle(graphiti, run, request))
        except Exception as e:
            send({"id": request["id"], "ok": False, "error": repr(e)})
        else:
            send({"id": request["id"], "ok": True, "result": result})


if __name__ == "__main__":
    main(*sys.argv[1:])
