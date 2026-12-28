"""Smoke test: a local model behind Mem0, Hindsight and Graphiti. Not part of the harness; see
docs/checks/local-model-smoke.md.

    env -i PATH=/usr/bin:/bin HOME=$LAB/home PYTHONDONTWRITEBYTECODE=1 python3 one_run.py \
        python3 smoke_local_model.py direct|mem0|hindsight|graphiti --lab LAB --systems SYSTEMS [--subjects 1,2,3]

LAB holds runtime/, dl-model/, cache/ (a copy of the model caches) and gets runs/. The script starts llama-server and a
logging proxy on loopback, runs one target, stops what it started and writes runs/<name>/{results.json,proxy.jsonl}.
"""
import argparse
import importlib.util
import itertools
import json
import os
import random
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
MODEL_FILE = "Qwen3-8B-Q4_K_M.gguf"
MAX_ANSWER = 1024  # the proxy lowers larger max_tokens to this; the longest good answer in the trials had 526
FIRST_SEED = 42  # request n of a run gets seed 42 + n: a system's retry must be able to get another answer
SUBJECTS = {  # invented: subject, attribute, old value, new value
    1: ("Harbin Quell", "favourite tea", "Morvane", "Kestrin"),
    2: ("Odessa Vantrell", "office city", "Duvalle", "Ostrey"),
    3: ("Perrin Lasko", "car model", "Falcor", "Brisco"),
}


def statement(n, new):
    subject, attribute, a, b = SUBJECTS[n]
    return f"The {attribute} of {subject} is now {b}." if new else f"The {attribute} of {subject} is {a}."


def question(n):
    return f"What is the {SUBJECTS[n][1]} of {SUBJECTS[n][0]}?"


def holds(texts, n):
    """Which of the two values each returned text has."""
    a, b = SUBJECTS[n][2:]
    return {"old": sum(a in t for t in texts), "new": sum(b in t for t in texts)}


def dump(path, data):
    path.write_text(json.dumps(data, indent=1, default=str) + "\n")


# ---------- children run by the Python of an install ----------

def child_embed():
    """JSON lines: a list of texts in, a list of vectors out."""
    protocol = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    from fastembed import TextEmbedding
    model = TextEmbedding(EMBED_MODEL)
    for line in sys.stdin:
        protocol.write(json.dumps([v.tolist() for v in model.embed(json.loads(line))]) + "\n")
        protocol.flush()


def child_mem0(run, subjects):
    from mem0 import Memory
    from mem0.memory import telemetry
    if telemetry.MEM0_TELEMETRY:
        raise SystemExit("Mem0 telemetry is on")
    memory = Memory.from_config({
        "llm": {"provider": "openai", "config": {"model": "local-model", "api_key": "sk-dummy-not-a-key",
                                                 "openai_base_url": os.environ["OPENAI_BASE_URL"]}},
        "vector_store": {"provider": "qdrant", "config": {"path": str(run / "data" / "qdrant"),
                                                          "embedding_model_dims": 384}},
        "embedder": {"provider": "fastembed", "config": {"model": EMBED_MODEL, "embedding_dims": 384}},
        "history_db_path": str(run / "data" / "history.db"),
    })
    out = {"saves": [], "asks": {}}
    for new in (False, True):
        for n in subjects:
            text, t = statement(n, new), time.time()
            try:
                answer, error = memory.add(text, user_id="smoke"), None  # infer=True is the default
            except Exception as e:
                answer, error = None, repr(e)
            out["saves"].append({"subject": n, "new": new, "text": text, "start": t,
                                 "seconds": time.time() - t, "answer": answer, "error": error})
            dump(run / "results.json", out)
    for n in subjects:
        found = memory.search(question(n), filters={"user_id": "smoke"})["results"]
        out["asks"][n] = {"search": [r["memory"] for r in found], "scores": [r.get("score") for r in found]}
    out["listing"] = memory.get_all(filters={"user_id": "smoke"}, top_k=1000)["results"]
    for n in subjects:
        out["asks"][n]["search_has"] = holds(out["asks"][n]["search"], n)
        out["asks"][n]["listing_has"] = holds([r["memory"] for r in out["listing"]], n)
    dump(run / "results.json", out)
    memory.close()


def child_graphiti(run, subjects):
    import asyncio
    from datetime import datetime, timezone
    spec = importlib.util.spec_from_file_location("graphiti_host", REPO / "memlab" / "hosts" / "graphiti_host.py")
    host = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(host)

    async def go():
        from graphiti_core.nodes import EpisodeType
        graphiti = await host.open_graphiti(run)  # the harness's own client set-up and path proofs
        out = {"saves": [], "asks": {}}
        for new in (False, True):
            for n in subjects:
                text, t = statement(n, new), time.time()
                try:
                    r = await graphiti.add_episode(
                        name="memlab note", episode_body=text, source=EpisodeType.text,
                        source_description="memlab note", reference_time=datetime.now(timezone.utc), group_id=host.GROUP)
                    answer, error = {"nodes": [x.name for x in r.nodes], "edges": [e.fact for e in r.edges]}, None
                except Exception as e:
                    answer, error = None, repr(e)
                out["saves"].append({"subject": n, "new": new, "text": text, "start": t,
                                     "seconds": time.time() - t, "answer": answer, "error": error})
                dump(run / "results.json", out)

        def edge(fact, valid_at, invalid_at, expired_at):
            return {"fact": fact, "valid_at": str(valid_at), "invalid_at": invalid_at and str(invalid_at),
                    "expired_at": expired_at and str(expired_at)}

        for n in subjects:
            found = (await graphiti.search(question(n), group_ids=[host.GROUP], limit=10)).edges
            out["asks"][n] = {"search": [edge(e.fact, e.valid_at, e.invalid_at, e.expired_at) for e in found]}
        rows = await host.rows(graphiti, "MATCH ()-[r:RELATES_TO]->() RETURN r.fact AS fact, r.valid_at AS v, "
                                         "r.invalid_at AS i, r.expired_at AS x")
        out["listing"] = [edge(r["fact"], r["v"], r["i"], r["x"]) for r in rows]
        episodes = await graphiti.nodes.episode.get_by_group_ids([host.GROUP])
        out["episodes"] = [e.content for e in episodes]
        for n in subjects:
            a = out["asks"][n]
            for key, edges in (("search", a["search"]), ("listing", out["listing"])):
                a[key + "_has"] = holds([e["fact"] for e in edges if not e["invalid_at"] and not e["expired_at"]], n)
                a[key + "_has_marked_outdated"] = holds(
                    [e["fact"] for e in edges if e["invalid_at"] or e["expired_at"]], n)
        dump(run / "results.json", out)
        await graphiti.close()

    asyncio.run(go())


# ---------- parent ----------

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def post(url, body, timeout=300):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        return json.load(response)


class Server:
    """llama-server, one slot, loopback only."""

    def __init__(self, lab, run):
        binary = next((lab / "runtime").glob("*/llama-server"))
        self.port = free_port()
        argv = [binary, "-m", lab / "dl-model" / MODEL_FILE, "--host", "127.0.0.1", "--port", self.port,
                "-c", 16384, "-np", 1, "--seed", 42, "--reasoning", "off", "--jinja", "--offline", "--no-ui",
                "--cache-ram", 2048, "--alias", "local-model"]  # else answers carry the model's path
        with open(run / "llama.log", "wb") as log:
            self.proc = subprocess.Popen([str(a) for a in argv], env={"HOME": str(run / "home"), "PATH": "/usr/bin:/bin"},
                                         stdout=log, stderr=log, stdin=subprocess.DEVNULL)
        start = time.time()
        while True:
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                opener.open(f"http://127.0.0.1:{self.port}/health", timeout=5).read()
                break
            except OSError:
                if self.proc.poll() is not None or time.time() - start > 120:
                    self.stop()
                    raise SystemExit("llama-server did not start; see llama.log")
                time.sleep(0.5)
        print(f"llama-server pid {self.proc.pid} ready in {time.time() - start:.0f} s", flush=True)

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def proxy(run, upstream, embed):
    """Serve /v1/chat/completions from llama-server and /v1/embeddings from fastembed; log both."""
    lock = threading.Lock()
    numbers = itertools.count()

    def log(record):
        with lock, open(run / "proxy.jsonl", "a") as f:
            f.write(json.dumps(record) + "\n")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, body):
            data = json.dumps(body).encode()
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                log({"client_gone": True, "path": self.path})

        def do_GET(self):
            self.reply(200, {"object": "list", "data": [{"id": "local-model", "object": "model"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            start = time.time()
            if self.path.endswith("/embeddings"):
                texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
                with lock:
                    embed.stdin.write(json.dumps(texts) + "\n")
                    embed.stdin.flush()
                    vectors = json.loads(embed.stdout.readline())
                if body.get("encoding_format") == "base64":
                    import array
                    import base64
                    vectors = [base64.b64encode(array.array("f", v).tobytes()).decode() for v in vectors]
                log({"path": self.path, "start": start, "embedded": len(texts), "input": texts})
                return self.reply(200, {"object": "list", "model": "bge-small", "usage": {
                    "prompt_tokens": 0, "total_tokens": 0}, "data": [
                        {"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vectors)]})
            sent = dict(body)
            sent.setdefault("seed", FIRST_SEED + next(numbers))
            for key in ("max_tokens", "max_completion_tokens"):
                if sent.get(key) and sent[key] > MAX_ANSWER:
                    sent[key] = MAX_ANSWER
            try:
                code, answer = 200, post(f"http://127.0.0.1:{upstream}{self.path}", sent)
            except urllib.error.HTTPError as e:
                code, answer = e.code, json.loads(e.read() or b"{}")
            except OSError as e:
                code, answer = 502, {"error": {"message": repr(e)}}
            log({"path": self.path, "start": start, "seconds": time.time() - start, "status": code,
                 "seed": sent["seed"], "request": body, "answer": answer})
            self.reply(code, answer)

    server = ThreadingHTTPServer(("127.0.0.1", free_port()), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/v1"


def conforms(value, schema, defs):
    """The parts of JSON schema that these systems use."""
    if "$ref" in schema:
        return conforms(value, defs[schema["$ref"].rsplit("/", 1)[1]], defs)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return any(conforms(value, s, defs) for s in schema[key])
    kinds = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
             "boolean": bool, "null": type(None)}
    kind = schema.get("type")
    if isinstance(kind, list):
        return any(conforms(value, {**schema, "type": k}, defs) for k in kind)
    if kind and not isinstance(value, kinds[kind]):
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if isinstance(value, dict):
        return (all(k in value for k in schema.get("required", [])) and
                all(conforms(value[k], s, defs) for k, s in schema.get("properties", {}).items() if k in value))
    if isinstance(value, list):
        return all(conforms(v, schema.get("items", {}), defs) for v in value)
    return True


def calls_summary(run):
    """One row per model call: what was asked for and whether the answer was good."""
    rows = []
    path = run / "proxy.jsonl"
    for line in path.read_text().splitlines() if path.exists() else []:
        r = json.loads(line)
        if "request" not in r:
            continue
        q, a = r["request"], r["answer"]
        form = q.get("response_format") or {}
        schema = (form.get("json_schema") or {}).get("schema") or form.get("schema")
        choice = (a.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content") or ""
        row = {"seconds": round(r["seconds"], 1), "status": r["status"], "format": form.get("type"),
               "schema_name": (form.get("json_schema") or {}).get("name"), "temperature": q.get("temperature"),
               "max_tokens": q.get("max_tokens") or q.get("max_completion_tokens"),
               "finish": choice.get("finish_reason"), "prompt_tokens": (a.get("usage") or {}).get("prompt_tokens"),
               "answer_tokens": (a.get("usage") or {}).get("completion_tokens"), "tools": bool(q.get("tools"))}
        if form:
            try:
                value = json.loads(re.sub(r"^\s*```(json)?|```\s*$", "", content))
                row["valid_json"] = True
                row["valid_schema"] = conforms(value, schema, schema.get("$defs", {})) if schema else None
            except ValueError:
                row["valid_json"] = False
        rows.append(row)
    return rows


EXPLAIN = (" The subject is the person or thing the fact is about, the attribute is the property that is stated, "
           "the value is what it is.")
DIRECT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["facts"], "properties": {"facts": {
    "type": "array", "items": {"type": "object", "additionalProperties": False,
                               "required": ["subject", "attribute", "value"],
                               "properties": {k: {"type": "string"} for k in ("subject", "attribute", "value")}}}}}


def direct(base, run, explain):
    rng = random.Random(1224)
    first = ["Ardel", "Brisa", "Corwin", "Delia", "Emric", "Faye", "Gannet", "Hollis", "Isolde", "Joren"]
    last = ["Marrow", "Tindale", "Vexley", "Okabe", "Saltash", "Quill", "Renwick", "Ashby", "Corlett", "Nyland"]
    attributes = ["favourite colour", "home town", "job title", "pet's name", "phone model", "locker number"]
    values = ["teal", "Varnholm", "archivist", "Biscuit", "Nokta 7", "418", "ochre", "Lisdale", "welder", "Pip"]
    results = []
    for i in range(20):
        truth = [(f"{rng.choice(first)} {rng.choice(last)}", rng.choice(attributes), rng.choice(values))
                 for _ in range(2)]
        text = " ".join(f"The {a} of {s} is {v}." for s, a, v in truth)
        body = {"model": "local-model", "temperature": 0, "seed": 42, "max_tokens": 400,
                "messages": [{"role": "user", "content": "Extract every fact as subject, attribute, value. Use the "
                                                         "words of the text." + (EXPLAIN if explain else "") +
                                                         "\n\n" + text}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "facts", "schema": DIRECT_SCHEMA}}}
        start = time.time()
        content = post(base + "/chat/completions", body)["choices"][0]["message"]["content"]
        row = {"text": text, "answer": content, "seconds": time.time() - start, "valid": False, "correct": False}
        try:
            value = json.loads(content)
            row["valid"] = conforms(value, DIRECT_SCHEMA, {})
            got = sorted((f["subject"], f["attribute"], f["value"].rstrip(".")) for f in value["facts"])
            row["correct"] = [tuple(x.lower() for x in g) for g in got] == \
                [tuple(x.lower() for x in t) for t in sorted(truth)]
        except (ValueError, KeyError, TypeError):
            pass
        results.append(row)
    seconds = sorted(r["seconds"] for r in results)
    summary = {"requests": 20, "valid": sum(r["valid"] for r in results), "correct": sum(r["correct"] for r in results),
               "seconds_median": (seconds[9] + seconds[10]) / 2, "seconds_min": seconds[0], "seconds_max": seconds[-1]}
    dump(run / "results.json", {"summary": summary, "rows": results})
    print(json.dumps(summary))


def replay(base, run, source):
    """Send two logged Graphiti requests again with ten seeds: how often does the answer run away or get midnight?"""
    logged = []
    for path in source:
        for line in path.read_text().splitlines():
            r = json.loads(line)
            if "request" in r:
                logged.append(r["request"])

    def named(name, text):
        return next(q for q in logged if q["response_format"]["json_schema"]["name"] == name
                    and text in q["messages"][-1]["content"])

    cases = {"entities": named("ExtractedEntities", "Odessa Vantrell"),
             "timestamps": named("EdgeTimestamps", "Perrin Lasko is Brisco")}
    out = {}
    for name, body in cases.items():
        for temperature in (body["temperature"], 0):
            rows = []
            for seed in range(1, 11 if temperature else 2):
                a = post(base + "/chat/completions", {**body, "temperature": temperature, "seed": seed,
                                                      "max_tokens": 600})["choices"][0]
                rows.append({"seed": seed, "finish": a["finish_reason"], "answer": a["message"]["content"]})
            out[f"{name} t={temperature}"] = rows
            dump(run / "results.json", out)
            print(name, "temperature", temperature, "runaway", sum(r["finish"] == "length" for r in rows),
                  "midnight", sum("T00:00:00" in r["answer"] for r in rows), "of", len(rows), flush=True)


def install_python(systems, name):
    return str(systems / name / ("venv/bin/python" if name == "graphiti" else "bin/python"))


def start_child(python, args, env, run, **kwargs):
    with open(run / "child.log", "ab") as log:
        kwargs.setdefault("stdout", log)
        return subprocess.Popen([python, "-I", "-B", __file__, *args], env=env, cwd=run, stderr=log, **kwargs)


def harness(args, run):
    """An adapter of the harness, used only for its set-up of folders, environment and servers."""
    sys.path.insert(0, str(REPO))
    os.environ.update(MEMLAB_LAB=str(args.lab), MEMLAB_SYSTEMS=str(args.systems), MEMLAB_CACHE=str(args.lab / "cache"))
    module = {"mem0": "mem0_oss", "hindsight": "hindsight", "graphiti": "graphiti"}[args.target]
    cls = {"mem0": "Mem0", "hindsight": "Hindsight", "graphiti": "Graphiti"}[args.target]
    system = getattr(importlib.import_module(f"memlab.adapters.{module}"), cls)(run)
    system.prepare()
    return system


def run_mem0(args, run, base):
    system = harness(args, run)
    env = {**system.env, "OPENAI_BASE_URL": base}
    child = start_child(install_python(args.systems, "mem0"), ["child-mem0", str(run), args.subjects], env, run)
    try:
        print("child exit", child.wait())
    finally:
        if child.poll() is None:
            child.kill()


def run_graphiti(args, run, base):
    system = harness(args, run)
    system.env["MEMLAB_MODEL_URL"] = base
    try:
        t = time.time()
        system.start_database("smoke")
        print(f"neo4j ready in {time.time() - t:.0f} s", flush=True)
        env = {**system.env, "MEMLAB_VENV": str(system.venv)}
        child = start_child(install_python(args.systems, "graphiti"), ["child-graphiti", str(run), args.subjects],
                            env, run)
        try:
            print("child exit", child.wait())
        finally:
            if child.poll() is None:
                child.kill()
    finally:
        if system.database is not None:
            system.stop_database(30)


def run_hindsight(args, run, base):
    system = harness(args, run)
    system.env.update({"HINDSIGHT_API_LLM_PROVIDER": "openai", "HINDSIGHT_API_LLM_BASE_URL": base,
                       "HINDSIGHT_API_LLM_API_KEY": "sk-dummy-not-a-key", "HINDSIGHT_API_LLM_MODEL": "local-model",
                       "HINDSIGHT_API_LLM_MAX_CONCURRENT": "1"})
    bank = "/v1/default/banks/memlab"
    subjects = [int(x) for x in args.subjects.split(",")]
    out = {"saves": [], "asks": {}}

    def settle():
        quiet = 0
        while quiet < 3:  # three looks in a row: consolidation is queued shortly after retain
            time.sleep(1)
            busy = sum(system.http("GET", f"{bank}/operations?status={s}")["total"] for s in ("pending", "processing"))
            quiet = 0 if busy else quiet + 1

    try:
        t = time.time()
        system.start_server("smoke")
        print(f"hindsight ready in {time.time() - t:.0f} s", flush=True)
        system.http("PUT", bank, {})
        for new in (False, True):
            for n in subjects:
                text, t = statement(n, new), time.time()
                try:
                    answer = system.http("POST", bank + "/memories", {"items": [{"content": text}], "async": False},
                                         timeout=240)
                    error, retained = None, time.time() - t
                    settle()
                except Exception as e:
                    answer, error, retained = None, repr(e), time.time() - t
                out["saves"].append({"subject": n, "new": new, "text": text, "start": t, "retain_seconds": retained,
                                     "seconds": time.time() - t - (3 if not error else 0), "answer": answer,
                                     "error": error})
                dump(run / "results.json", out)
        listing = system.http("GET", bank + "/memories/list?limit=1000")
        out["listing"] = listing["items"]
        out["operations"] = system.http("GET", bank + "/operations?limit=100")
        for n in subjects:
            a = out["asks"][n] = {}
            for key, extra in (("search", {}), ("search_observations", {"types": ["observation"]})):
                found = system.http("POST", bank + "/memories/recall", {"query": question(n), **extra},
                                    timeout=60)["results"]
                a[key] = [{k: r.get(k) for k in ("text", "type", "occurred_start", "mentioned_at")} for r in found]
                a[key + "_has"] = holds([r["text"] for r in a[key]], n)
            a["listing_has"] = holds([r["text"] for r in out["listing"]], n)
        dump(run / "results.json", out)
    finally:
        if system.server is not None:
            system.stop_server(30)
        system.remove_segments()


def main():
    if sys.argv[1] == "child-embed":
        return child_embed()
    if sys.argv[1].startswith("child-"):
        child = child_mem0 if sys.argv[1] == "child-mem0" else child_graphiti
        return child(Path(sys.argv[2]), [int(x) for x in sys.argv[3].split(",")])

    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["direct", "mem0", "hindsight", "graphiti", "replay"])
    parser.add_argument("--lab", type=Path, required=True)
    parser.add_argument("--systems", type=Path)
    parser.add_argument("--subjects", default="1,2,3")
    parser.add_argument("--explain", action="store_true", help="direct: define the three fields in the prompt")
    parser.add_argument("--source", type=Path, nargs="*", help="replay: proxy.jsonl files of graphiti runs")
    parser.add_argument("--max-seconds", type=int, default=285)
    args = parser.parse_args()
    args.lab = args.lab.resolve()
    args.systems = args.systems and args.systems.resolve()
    run = args.lab / "runs" / f"{args.target}-{time.strftime('%H%M%S')}"
    (run / "home").mkdir(parents=True)

    def stop(signum, frame):
        raise SystemExit(f"stopped by signal {signum}")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGALRM, stop)
    signal.alarm(args.max_seconds)

    started, server, embed = time.time(), None, None
    try:
        server = Server(args.lab, run)
        if args.target == "graphiti":
            env = {"HOME": str(run / "home"), "PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1",
                   "FASTEMBED_CACHE_PATH": str(args.lab / "cache" / "fastembed")}
            embed = start_child(install_python(args.systems, "mem0"), ["child-embed"], env, run,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        base = proxy(run, server.port, embed)
        if args.target == "direct":
            direct(base, run, args.explain)
        elif args.target == "replay":
            replay(base, run, [p.resolve() for p in args.source])
        else:
            {"mem0": run_mem0, "hindsight": run_hindsight, "graphiti": run_graphiti}[args.target](args, run, base)
    finally:
        signal.alarm(0)
        if embed:
            embed.kill()
        if server:
            server.stop()
        dump(run / "calls.json", calls_summary(run))
        print(f"run {run.name}, {time.time() - started:.0f} s", flush=True)


if __name__ == "__main__":
    main()
