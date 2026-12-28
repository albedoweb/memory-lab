"""Fake OpenAI-compatible model endpoint on 127.0.0.1 for the Graphiti adapter. No model: fixed answers by plain rules.

It belongs to the test, not to the tested system: it lives outside the tested process group and is never killed with it.
Every request is logged; the same request always gets the same answer. What it answers for every call type:
docs/adapters/graphiti.md. By hand: fake_model.py PORT LOG_FILE.
"""
import ast
import base64
import hashlib
import json
import math
import re
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SENTENCE = re.compile(r"The (?P<attr>[a-z]+(?: [a-z]+)*) of (?P<subject>[A-Z][a-z]+ [A-Z][a-z]+) is "
                      r"(?P<value>[a-z]{10})\.")
DIMS = 1024  # Graphiti's default EMBEDDING_DIM


def section(text, tag):
    found = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S)
    if not found:
        raise ValueError(f"no <{tag}> section in the prompt")
    return found.group(1).strip()


def sentences(text):
    return list(SENTENCE.finditer(text))


def extracted_entities(text):
    names = []
    for found in sentences(section(text, "TEXT")):
        names += [found["subject"], found["value"]]
    return {"extracted_entities": [{"name": n, "entity_type_id": 0, "episode_indices": [0]}
                                   for n in dict.fromkeys(names)]}


def extracted_edges(text):
    return {"edges": [{"source_entity_name": f["subject"], "target_entity_name": f["value"],
                       "relation_type": "HAS_" + f["attr"].upper().replace(" ", "_"), "fact": f[0],
                       "valid_at": None, "invalid_at": None, "episode_indices": [0]}
                      for f in sentences(section(text, "CURRENT_MESSAGE"))]}


def node_resolutions(text):
    """A duplicate is an existing entity with the same name, ignoring case; nothing else."""
    new = json.loads(section(text, "ENTITIES"))
    old = {}
    for row in json.loads(section(text, "EXISTING ENTITIES")):
        old.setdefault(row["name"].lower(), row["candidate_id"])
    return {"entity_resolutions": [{"id": row["id"], "name": row["name"],
                                    "duplicate_candidate_id": old.get(row["name"].lower(), -1)} for row in new]}


def edge_duplicate(text):
    """A duplicate is an existing fact with the same text. Nothing ever contradicts anything."""
    new = section(text, "NEW FACT")
    old = ast.literal_eval(section(text, "EXISTING FACTS") or "[]")
    return {"duplicate_facts": [row["idx"] for row in old if row["fact"] == new], "contradicted_facts": []}


def summaries(text):
    """The old summary plus the sentences of the prompt's messages that name the entity and are not in it."""
    tag = "MESSAGES" if "<MESSAGES>" in text else "EPISODES"
    seen = list(dict.fromkeys(f[0] for f in sentences(section(text, tag))))
    found = []
    for row in json.loads(section(text, "ENTITIES")):
        old = row.get("summary") or ""
        new = [s for s in seen if row["name"] in s and s not in old]
        if old or new:
            found.append({"name": row["name"], "summary": " ".join([old, *new]).strip()})
    return {"summaries": found}


def timestamps(text):
    return {"valid_at": None, "invalid_at": None}


ANSWERS = {"ExtractedEntities": extracted_entities, "ExtractedEdges": extracted_edges,
           "NodeResolutions": node_resolutions, "EdgeDuplicate": edge_duplicate,
           "SummarizedEntities": summaries, "EdgeTimestamps": timestamps}


def embedding(text):
    """A unit vector from the hashed words: the same words give the same vector."""
    vector = [0.0] * DIMS
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        digest = hashlib.sha256(word.encode()).digest()
        vector[int.from_bytes(digest[:4], "big") % DIMS] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in vector))
    if not norm:
        vector[0] = norm = 1.0
    return [v / norm for v in vector]


def answer(path, body):
    """(call type, answer). An unknown call raises: it must never pass in silence."""
    if path.endswith("/embeddings"):
        texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
        rows = []
        for i, text in enumerate(texts):
            vector = embedding(text)
            if body.get("encoding_format") == "base64":
                vector = base64.b64encode(struct.pack(f"<{DIMS}f", *vector)).decode()
            rows.append({"object": "embedding", "index": i, "embedding": vector})
        return "embeddings", {"object": "list", "data": rows, "model": body["model"],
                              "usage": {"prompt_tokens": 0, "total_tokens": 0}}
    if path.endswith("/chat/completions"):
        name = body["response_format"]["json_schema"]["name"]
        content = ANSWERS[name](body["messages"][-1]["content"])
        return name, {"id": "fake", "object": "chat.completion", "created": 0, "model": body["model"],
                      "choices": [{"index": 0, "finish_reason": "stop",
                                   "message": {"role": "assistant", "content": json.dumps(content)}}],
                      "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}
    raise ValueError(f"unknown path {path}")


def serve(port, log_path):
    """Start serving in a daemon thread; returns the server."""
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            record = {"path": self.path}
            try:
                body = json.loads(raw)
                record["request"] = body
                record["call"], reply = answer(self.path, body)
                status = 200
                if record["call"] != "embeddings":
                    record["answer"] = reply["choices"][0]["message"]["content"]
            except Exception as e:
                status, reply = 400, {"error": {"message": f"fake model: {e!r}"}}
                record["error"] = repr(e)
            with lock, open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
            data = json.dumps(reply).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:  # the caller was killed while it waited
                self.close_connection = True

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        def handle_error(self, request, client_address):  # a killed caller resets its connection
            if not isinstance(sys.exc_info()[1], ConnectionError):
                super().handle_error(request, client_address)

    server = Server(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    serve(int(sys.argv[1]), sys.argv[2])
    threading.Event().wait()
