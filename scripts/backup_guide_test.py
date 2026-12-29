#!/usr/bin/env python3
"""Does docs/BACKUP-GUIDE.md give a reader their memory back, with its commands exactly as typed?

  backup_guide_test.py run SYSTEM:SHELL:KIND[:PASS] ...     one trial each, one after another

SYSTEM mem0 | basic-memory | hindsight | graphiti; SHELL zsh | bash; KIND
  main     restore over the existing store (5 newer facts in it)
  lost     the live store is gone before the restore
  copy2    a second copy into the same backup folder, then a restore
  newterm  restore in a new terminal, nothing set;  nob: Set lines but no B;  noset: B but no Set lines
  twice    restore run twice in a row
  paste    the Copy block and the Restore block, each pasted at once
  folder   (graphiti) compose folder not called `docker`;  down: container removed by `down` before the restore

The page's command blocks are read from the page and typed, line by line, into an interactive `zsh -f` or
`bash --norc` on a terminal, under a fresh HOME in lab/guide/ and under sandbox-exec (writes only inside the trial
folder and /private/tmp; the real user's memory folders cannot be read). Before every part the shell's HOME is
checked. Records: docs/checks/backup/$ROUND.jsonl (guide2 by default).
"""
import asyncio
import hashlib
import http.client
import json
import os
import pty
import random
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT.parent / "lead" / "lab"
WORK = ROOT / "lab" / os.environ.get("ROUND", "guide2")
OUT = ROOT / "docs" / "checks" / "backup" / (os.environ.get("ROUND", "guide2") + ".jsonl")
# PAGE=path: the same test on another text of the page (the proposed one)
PAGE = Path(os.environ.get("PAGE") or ROOT / "docs" / "BACKUP-GUIDE.md").resolve()
HERE = Path(__file__).resolve()
REAL = Path(__import__("pwd").getpwuid(os.getuid()).pw_dir)
DOCKER = str(REAL / ".docker/bin/docker")
DOCKER_HOST = f"unix://{REAL}/.docker/run/docker.sock"
COMPOSE_PLUGIN = "/Applications/Docker.app/Contents/Resources/cli-plugins/docker-compose"
PROJECT = "memlab-guide2"

# every docker run typed by the reader gets the lab's name and limits
LIMITS = ("docker run --rm ", f"docker run --rm --name {PROJECT}-admin --memory 4g --cpus 2 --pull never ")
VOLUME = PROJECT + "_neo4j_data"
MARKER = "backup test, blue kettle"
FACTS, LATER = 49, 5  # 49 facts and the marker


def clean(text):
    host = socket.gethostname()
    for old, new in ((host, "$HOST"), (host.split(".")[0], "$HOST"), (str(ROOT), "<work>"),
                     (str(ROOT.parent), "<work>S"), (str(REAL), "$REALHOME"), (REAL.name, "$USER")):
        text = text.replace(old, new)
    return text


def record(row):
    OUT.parent.mkdir(parents=True, exist_ok=True)
    row = {**row, "at": time.strftime("%H:%M:%S")}  # wall clock: a sleeping Mac shows
    with open(OUT, "a") as f:
        f.write(clean(json.dumps(row)) + "\n")
    print(clean(json.dumps(row))[:700], flush=True)


def fact(tag, n):
    r = random.Random(f"{tag}:{n}")
    token = "".join(r.choices("abcdefghijklmnopqrstuvwxyz", k=10))
    name = " ".join("".join(r.choices("bdfgklmnprstv", k=1)[0] + r.choice("aeiou") + r.choice("lnrs")
                            for _ in range(2)).capitalize() for _ in range(2))
    attr = r.choice(["locker code", "badge word", "gate phrase", "parcel tag", "vault name", "radio sign"])
    return token, f"The {attr} of {name} is {token}."


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def port_busy(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


# ------------------------------------------------------------------ the page

def fenced():
    """{section: [[lines] of each code block]}; the first block (before any heading) is 'setup'."""
    blocks, section, inside = {}, "setup", False
    for line in PAGE.read_text().splitlines():
        if line.startswith("## "):
            section = {"Mem0": "mem0", "Basic": "basic-memory", "Hindsight": "hindsight", "Graphiti": "graphiti"}[
                line[3:].split()[0]]
        elif line.startswith("```"):
            inside = not inside
            if inside:
                blocks.setdefault(section, []).append([])
        elif inside:
            blocks[section][-1].append(line)
    return blocks


def page_blocks():
    return {k: [line for block in v for line in block] for k, v in fenced().items()}


def parts(system):
    """set (may be empty) / copy / count / restore."""
    blocks = fenced()[system]
    return {"set": [line for block in blocks[:-3] for line in block], "copy": blocks[-3], "count": blocks[-2],
            "restore": blocks[-1]}


def guard(text):
    """Nothing typed may name a volume that is not the lab's."""
    if re.search(r"(?<!memlab-guide2_)docker_neo4j", text):
        raise SystemExit("UNSAFE: a volume that is not the lab's: " + text)


def command(lines):
    """The lines without comment lines."""
    return [line for line in lines if not line.startswith("#")]


# ------------------------------------------------------------------ the reader's terminal

class Shell:
    def __init__(self, kind, trial, env, cwd):
        self.trial, self.kind = trial, kind
        program = (["/bin/zsh", "-f", "-i", "+o", "zle"] if kind == "zsh"
                   else ["/bin/bash", "--norc", "--noprofile", "--noediting", "-i"])
        argv = ["/usr/bin/sandbox-exec", "-f", str(trial.profile), *program]
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd)
            os.execve(argv[0], argv, env)
        self.buf = ""
        self._read(2)
        hook = ("unsetopt promptsp promptcr; PS1=''; RPS1=''; PS2='@@PS2@@'; precmd(){ print -r -- \"@@RC $?\"; }"
                if kind == "zsh" else "PS1=''; PS2='@@PS2@@'; PROMPT_COMMAND='echo \"@@RC $?\"'")
        self._send("stty -echo; " + hook)
        self._until(r"@@RC \d+\r?\n", 20)
        self._read(0.5)
        self.buf = ""

    def _send(self, text):
        os.write(self.fd, (text + "\n").encode())

    def _read(self, wait):
        end = time.monotonic() + wait
        while True:
            ready, _, _ = select.select([self.fd], [], [], max(0.0, min(0.1, end - time.monotonic())))
            if ready:
                try:
                    data = os.read(self.fd, 65536)
                except OSError:
                    return
                if not data:
                    return
                self.buf += data.decode(errors="replace")
            if time.monotonic() >= end:
                return

    def _until(self, pattern, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            m = re.search(pattern, self.buf)
            if m:
                out, self.buf = self.buf[:m.start()], self.buf[m.end():]
                return m, out
            self._read(0.05)
        return None, self.buf

    def line(self, text, timeout=300):
        """Type one line; -> (exit code or 'more input wanted' or 'timeout', output)."""
        self.buf = ""
        self._send(text)
        m, out = self._until(r"@@RC (\d+)\r?\n|@@PS2@@", timeout)
        if m is None:
            return "timeout", out.replace("\r", "")
        return (int(m[1]) if m[1] is not None else "more input wanted"), out.replace("\r", "")

    def interrupt(self):
        """Ctrl-C, then wait until the shell answers a fresh line again."""
        os.write(self.fd, b"\x03")
        self._read(1)
        for n in range(3):
            self.buf = ""
            self._send(f"echo @@SY''NC{n}")
            if self._until(rf"@@SYNC{n}\r?\n@@RC \d+\r?\n", 5)[0]:
                self._read(0.3)
                self.buf = ""
                return
        raise RuntimeError("the shell did not come back after Ctrl-C: " + repr(self.buf[-300:]))

    def check_home(self):
        rc, out = self.line('echo "@@HOME=$HOME"', 20)
        home = re.search(r"@@HOME=(\S+)", out)
        if rc != 0 or not home or Path(home[1]) != self.trial.home or WORK not in self.trial.home.parents \
                or self.trial.home == REAL:
            raise SystemExit(f"UNSAFE: shell HOME is not the trial HOME: {out!r}")

    def type(self, part, lines, subs, timeout=300, **note):
        """The lines of one part as typed by a reader. Every line and its answer is recorded."""
        self.check_home()
        result, stuck = [], False
        for text in lines:
            if not text.strip():
                continue
            run = text
            for old, new in subs:
                run = run.replace(old, new)
            guard(run)
            started = time.monotonic()
            rc, out = self.line(run, timeout)
            stuck = rc == "more input wanted"
            result.append({"line": run, "rc": rc, "out": out.strip()[-900:], "s": round(time.monotonic() - started, 2)})
            if rc == "timeout":
                self.interrupt()
                break
        if stuck:  # an open quote swallowed what followed: a real reader presses Ctrl-C
            self.interrupt()
            result.append({"line": "<Ctrl-C: the shell was still waiting for more input after the last line>"})
        self.trial.note("page", part=part, commands=result, **note)
        return result

    def paste(self, lines, subs, timeout=200):
        """All lines at once, as a reader pastes a block."""
        self.check_home()
        text = "\n".join(lines)
        for old, new in subs:
            text = text.replace(old, new)
        guard(text)
        self.buf = ""
        self._send(text)
        quiet, end = time.monotonic(), time.monotonic() + timeout
        typed = sum(1 for line in lines if line.strip())
        # done when every line has answered; a line eaten by a program never answers: then 40 s of silence
        while (time.monotonic() < end and time.monotonic() - quiet < 40
               and len(re.findall(r"@@RC \d+\r?\n", self.buf)) < typed):
            size = len(self.buf)
            self._read(0.3)
            if len(self.buf) != size:
                quiet = time.monotonic()
        out = self.buf.replace("\r", "")
        stuck = out.rstrip().endswith("@@PS2@@")
        if stuck:
            self.interrupt()
        return {"typed": text, "out": out[-3000:], "left_waiting_for_input": stuck}

    def close(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
            os.close(self.fd)
        except OSError:
            pass


# ------------------------------------------------------------------ one trial's folder

class Trial:
    def __init__(self, system, shell, kind, number):
        self.system, self.shell, self.kind, self.number = system, shell, kind, number
        self.dir = WORK / f"{system}-{shell}-{kind}-{number}"
        shutil.rmtree(self.dir, ignore_errors=True)
        self.home = self.dir / "home"
        (self.home / "tmp").mkdir(parents=True)
        (self.dir / "work").mkdir()
        self.profile = self.dir / "sandbox.sb"
        hidden = " ".join(f'(subpath "{REAL / n}")' for n in
                          (".mem0", ".basic-memory", "basic-memory", ".hindsight", ".pg0", ".codex", "memory-backup"))
        self.profile.write_text(
            '(version 1)(allow default)(deny file-write*)'
            '(allow process-exec (literal "/bin/ps") (with no-sandbox))'
            f'(allow file-write* (subpath "{self.dir}") (subpath "/private/tmp") (subpath "/private/var/folders") (subpath "/dev"))'
            f'(deny file* {hidden} (subpath "/private/tmp/qdrant"))')
        self.subs, self.substitutions = [], []
        self.q = self.dir / "qdrant-q"

    def env(self, **extra):
        proxy = "http://127.0.0.1:9"
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(self.home), "TMPDIR": str(self.home / "tmp"),
               "LANG": "en_US.UTF-8", "DO_NOT_TRACK": "1", "NO_PROXY": "127.0.0.1,localhost",
               "no_proxy": "127.0.0.1,localhost", "HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "ALL_PROXY": proxy,
               "http_proxy": proxy, "https_proxy": proxy, "all_proxy": proxy, "TERM": "dumb"}
        env.update(extra)
        return env

    def sandboxed(self, argv):
        return ["/usr/bin/sandbox-exec", "-f", str(self.profile), *map(str, argv)]

    def note(self, what, **row):
        record({"system": self.system, "shell": self.shell, "trial": self.kind, "pass": self.number, "what": what, **row})


# ------------------------------------------------------------------ JSON-line hosts

class Host:
    def __init__(self, argv, env, cwd, log):
        self.p = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=open(log, "a"), text=True)
        self.answer()

    def answer(self):
        ready, _, _ = select.select([self.p.stdout], [], [], 240)
        line = self.p.stdout.readline() if ready else ""
        if not line:
            self.p.kill()
            raise RuntimeError("host did not answer")
        a = json.loads(line)
        if "error" in a:
            raise RuntimeError(a["error"])
        return a["ok"]

    def call(self, op, **args):
        self.p.stdin.write(json.dumps({"op": op, **args}) + "\n")
        self.p.stdin.flush()
        return self.answer()

    def close(self):
        if self.p.poll() is None:
            self.p.stdin.close()
            try:
                self.p.wait(120)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()


def serve(handle):
    """Answer JSON lines on the real stdout; libraries' prints go to stderr."""
    real = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)

    def say(row):
        real.write(json.dumps(row) + "\n")
        real.flush()
    say({"ok": True})
    for line in sys.stdin:
        request = json.loads(line)
        try:
            say({"ok": handle(request.pop("op"), **request)})
        except Exception as e:
            say({"error": repr(e)[:600]})


def host_mem0(q):
    from mem0 import Memory
    m = Memory.from_config({"vector_store": {"provider": "qdrant", "config": {"path": q, "embedding_model_dims": 384}},
                            "embedder": {"provider": "fastembed",
                                         "config": {"model": "BAAI/bge-small-en-v1.5", "embedding_dims": 384}}})

    def handle(op, text=None):
        if op == "save":
            r = m.add(text, user_id="u", infer=False)["results"]
            assert len(r) == 1 and r[0]["event"] == "ADD", r
            return r[0]["id"]
        if op == "search":
            return [r["memory"] for r in m.search(text, filters={"user_id": "u"}, top_k=5)["results"]]
        return [r["memory"] for r in m.get_all(filters={"user_id": "u"}, top_k=10000)["results"]]
    serve(handle)
    m.close()


def host_graphiti(port, model_url):
    from datetime import datetime, timezone

    from graphiti_core import Graphiti
    from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient
    from graphiti_core.driver.neo4j_driver import Neo4jDriver
    from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
    from graphiti_core.llm_client import LLMConfig, LLMRuntime, LLMTransport
    from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient
    from graphiti_core.nodes import EpisodeType
    from graphiti_core.telemetry.telemetry import is_telemetry_enabled
    assert not is_telemetry_enabled()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    key = "sk-dummy-not-a-key"
    config = LLMConfig(api_key=key, base_url=model_url, model="memlab-fake")
    g = Graphiti(graph_driver=Neo4jDriver(f"bolt://127.0.0.1:{port}", "neo4j", "demodemo"),
                 llm_runtime=LLMRuntime(model=LLMTransport(OpenAIGenericClient(config=config)).model("memlab-fake")),
                 embedder=OpenAIEmbedder(config=OpenAIEmbedderConfig(api_key=key, base_url=model_url,
                                                                     embedding_model="memlab-fake")),
                 cross_encoder=OpenAIRerankerClient(config=config))
    loop.run_until_complete(g.build_indices_and_constraints())

    def handle(op, text=None):
        if op == "save":
            r = loop.run_until_complete(g.add_episode(
                name="note", episode_body=text, source=EpisodeType.text, source_description="note",
                reference_time=datetime.now(timezone.utc), group_id="guide"))
            return r.episode.uuid
        if op == "search":
            return search(text)
        episodes = loop.run_until_complete(g.nodes.episode.get_by_group_ids(["guide"]))
        return [e.content for e in episodes]

    def search(text):
        found = loop.run_until_complete(g.search(text, group_ids=["guide"]))
        return [e.fact for e in getattr(found, "edges", found)]
    serve(handle)


# ------------------------------------------------------------------ Basic Memory over MCP

class Mcp:
    def __init__(self, T):
        cache = T.home / "fastembed"
        if not cache.exists():
            subprocess.run(["/bin/cp", "-c", "-R", str(SHARED / "cache/fastembed"), str(cache)], check=True)
        env = T.env(BASIC_MEMORY_NO_PROMOS="1", BASIC_MEMORY_AUTO_UPDATE="false", FASTEMBED_CACHE_PATH=str(cache),
                    HF_HUB_OFFLINE="1")
        self.p = subprocess.Popen(T.sandboxed([SHARED / "systems/basic-memory/bin/basic-memory", "mcp"]),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, cwd=T.dir / "work",
                                  stderr=open(T.dir / "server.err", "a"), text=True)
        self.n = 0
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "guide", "version": "0"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message):
        self.p.stdin.write(json.dumps(message) + "\n")
        self.p.stdin.flush()

    def request(self, method, params):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while True:
            ready, _, _ = select.select([self.p.stdout], [], [], 240)
            line = self.p.stdout.readline() if ready else ""
            if not line:
                raise RuntimeError("basic-memory does not answer")
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("id") == self.n and "method" not in m:
                if "error" in m:
                    raise RuntimeError(str(m["error"]))
                return m["result"]

    def tool(self, name, arguments):
        r = self.request("tools/call", {"name": name, "arguments": arguments})
        text = "\n".join(c.get("text", "") for c in r.get("content", []))
        if r.get("isError"):
            raise RuntimeError(text[:600])
        return text

    def close(self):
        if self.p.poll() is None:
            self.p.stdin.close()
            try:
                self.p.wait(120)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()


# ------------------------------------------------------------------ the four systems
# start/stop, save(text), listed() -> all stored texts, search(query) -> texts, lose(), reader env and substitutions

class Mem0:
    def __init__(self, T):
        self.T, self.h = T, None
        T.subs = [("Q=/tmp/qdrant", f"Q={T.q}")]
        T.substitutions = [f"Q=/tmp/qdrant -> Q=<trial>/qdrant-q (also the server's path)",
                           "Mem0 used as a library, add(infer=False), local fastembed embedder, no model"]

    def reader(self):
        return self.T.env()

    def start(self):
        env = self.T.env(MEM0_TELEMETRY="False", HF_HUB_OFFLINE="1", OPENAI_API_KEY="sk-dummy-not-a-key",
                         OPENAI_BASE_URL="http://127.0.0.1:9/v1",
                         FASTEMBED_CACHE_PATH=str(SHARED / "cache/fastembed"))
        self.h = Host(self.T.sandboxed([SHARED / "systems/mem0/bin/python", "-I", "-B", HERE, "host-mem0", self.T.q]),
                      env, self.T.dir / "work", self.T.dir / "server.err")

    def stop(self):
        if self.h:
            self.h.close()
        self.h = None

    def save(self, text):
        return self.h.call("save", text=text)

    def listed(self):
        return self.h.call("list")

    def search(self, query):
        return self.h.call("search", text=query)

    def folders(self):
        return [self.T.q, self.T.home / ".mem0"]


class BasicMemory:
    def __init__(self, T):
        self.T, self.m, self.n = T, None, 0
        T.substitutions = ["server: `basic-memory mcp` from the shared install, semantic search with the cached local model"]

    def reader(self):
        return self.T.env()

    def start(self):
        self.m = Mcp(self.T)

    def stop(self):
        if self.m:
            self.m.close()
        self.m = None

    def save(self, text, project="main"):
        title = "note " + hashlib.sha1(text.encode()).hexdigest()[:10]
        answer = self.m.tool("bm_write", {"project": project, "title": title, "directory": "facts", "content": text})
        if not answer.startswith("# Created") and not answer.startswith("Created"):
            raise RuntimeError(answer[:300])
        return title

    def listed(self, project="main"):
        out, page = [], 1
        while True:
            a = json.loads(self.m.tool("bm_list", {"project": project, "path": "facts", "page": page,
                                                   "page_size": 100, "output_format": "json"}))
            for node in a["nodes"]:
                if node.get("file_path"):
                    got = json.loads(self.m.tool("bm_read", {"project": project, "identifier": node["file_path"],
                                                             "output_format": "json"}))
                    out.append(str(got.get("content")))
            if not a.get("has_more"):
                return out
            page += 1

    def search(self, query):
        a = json.loads(self.m.tool("bm_search", {"project": "main", "query": query, "page_size": 5,
                                                 "output_format": "json"}))
        return [str(r.get("content") or r.get("matched_chunk") or r.get("title")) for r in a.get("results", [])]

    def folders(self):
        return [self.T.home / "basic-memory", self.T.home / ".basic-memory"]


class Hindsight:
    install = SHARED / "systems/hindsight"
    bank = "guidebank"

    def __init__(self, T, url=None):
        self.T, self.p, self.url = T, None, url
        self.port = 8888 if not port_busy(8888) else free_port()
        T.subs = [("/banks/BANK/", f"/banks/{self.bank}/")] + ([("localhost:8888", f"localhost:{self.port}")]
                                                               if self.port != 8888 else [])
        T.substitutions = [f"BANK -> {self.bank}", f"server port {self.port}",
                           "hindsight-admin found through PATH (the install's bin folder added)",
                           "shell and server: LLM provider none, rrf reranker, offline model cache; no "
                           "HINDSIGHT_API_DATABASE_URL (default pg0)"]

    def settings(self):
        env = {"HINDSIGHT_API_LLM_PROVIDER": "none", "HINDSIGHT_API_RERANKER_PROVIDER": "rrf",
               "HF_HOME": str(SHARED / "cache/hf"), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
               "HF_HUB_DISABLE_TELEMETRY": "1", "LITELLM_LOCAL_MODEL_COST_MAP": "True",
               "FASTMCP_CHECK_FOR_UPDATES": "off"}
        if self.url:
            env["HINDSIGHT_API_DATABASE_URL"] = self.url
        return env

    def reader(self):
        return self.T.env(**self.settings(), PATH=f"/usr/bin:/bin:/usr/sbin:/sbin:{self.install}/bin")

    def http(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        try:
            c.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json"})
            r = c.getresponse()
            data = r.read().decode()
            if r.status >= 300:
                raise RuntimeError(f"{r.status} {data[:300]}")
            return json.loads(data)
        finally:
            c.close()

    def start(self):
        if port_busy(self.port):
            raise RuntimeError("port taken")
        (self.T.dir / "work/.env").touch()
        env = self.T.env(**self.settings(), HINDSIGHT_API_HOST="127.0.0.1", HINDSIGHT_API_PORT=str(self.port))
        log = open(self.T.dir / "server.err", "a")
        self.p = subprocess.Popen(self.T.sandboxed([self.install / "bin/hindsight-api"]), env=env,
                                  cwd=self.T.dir / "work", stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                  start_new_session=True)
        for _ in range(900):
            if self.p.poll() is not None:
                break
            try:
                self.http("GET", "/health")
                return
            except Exception:
                time.sleep(0.2)
        self.stop()
        raise RuntimeError("hindsight did not start: " + (self.T.dir / "server.err").read_text()[-2000:])

    def stop(self):
        if self.p and self.p.poll() is None:
            os.killpg(self.p.pid, signal.SIGTERM)
            try:
                self.p.wait(90)
            except subprocess.TimeoutExpired:
                os.killpg(self.p.pid, signal.SIGKILL)
                self.p.wait(30)
        self.p = None

    def pidfiles(self):
        return list(self.T.home.glob(".pg0/instances/*/data/postmaster.pid"))

    def stop_pg(self):
        """Stop an embedded PostgreSQL of this trial that is still running (by the pid in its own pidfile)."""
        for f in self.pidfiles():
            try:
                pid = int(f.read_text().split()[0])
                os.kill(pid, signal.SIGINT)
                for _ in range(200):
                    os.kill(pid, 0)
                    time.sleep(0.1)
            except (OSError, ValueError):
                pass

    def save(self, text):
        a = self.http("POST", f"/v1/default/banks/{self.bank}/memories", {"items": [
            {"content": text, "document_id": "d-" + hashlib.sha1(text.encode()).hexdigest()[:12]}], "async": False})
        assert a.get("success"), a

    def listed(self):
        a = self.http("GET", f"/v1/default/banks/{self.bank}/memories/list?limit=1000")
        return [i["text"] for i in a.get("items", [])]

    def search(self, query):
        a = self.http("POST", f"/v1/default/banks/{self.bank}/memories/recall", {"query": query})
        return [r["text"] for r in a["results"]][:5]

    def folders(self):
        return [self.T.home / ".pg0/instances"]


class Graphiti:
    def __init__(self, T):
        self.T, self.h, self.model = T, None, None
        self.bolt, self.http_port = free_port(), free_port()
        source = (SHARED / "src/graphiti/mcp_server/docker/docker-compose-neo4j.yml").read_text()
        head, rest = source.split("  graphiti-mcp:", 1)
        other = T.kind == "folder"  # a compose folder with its own name: compose takes the project name from it
        self.dir = T.dir / "work" / (PROJECT + "-myfolder") if other else T.dir / "work"
        self.dir.mkdir(exist_ok=True)
        self.volume = f"{PROJECT}-myfolder_neo4j_data" if other else VOLUME
        compose = ("" if other else f"name: {PROJECT}\n") + head.replace("127.0.0.1:7474:7474", f"127.0.0.1:{self.http_port}:7474") \
            .replace("127.0.0.1:7687:7687", f"127.0.0.1:{self.bolt}:7687") \
            .replace("    healthcheck:", "    mem_limit: 4g\n    cpus: 2\n    pull_policy: never\n    healthcheck:") \
            + "volumes:" + rest.split("\nvolumes:", 1)[1]
        (self.dir / "docker-compose-neo4j.yml").write_text(compose)
        plugins = T.home / ".docker/cli-plugins"
        plugins.mkdir(parents=True)
        (plugins / "docker-compose").symlink_to(COMPOSE_PLUGIN)
        T.subs = [("docker_neo4j_data", self.volume), LIMITS]
        T.substitutions = [f"volume docker_neo4j_data -> {self.volume}; compose project from "
                           f"{'the folder name' if other else 'name: ' + PROJECT}; host ports changed",
                           f"`{LIMITS[0]}` -> `{LIMITS[1]}`",
                           "compose copy: only the neo4j service (no graphiti-mcp container), 4 GB / 2 CPUs, pull never",
                           "shell starts in the folder of the compose file; docker reached by DOCKER_HOST",
                           "Graphiti from the shared install, scripted model and embedder on 127.0.0.1; the marker "
                           "gets one extra sentence the scripted model can turn into a fact"]

    def reader(self):
        return self.T.env(PATH=f"/usr/bin:/bin:/usr/sbin:/sbin:{REAL}/.docker/bin", DOCKER_HOST=DOCKER_HOST)

    def docker(self, *args, check=True, timeout=300):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.T.home), "DOCKER_HOST": DOCKER_HOST}
        p = subprocess.run([DOCKER, *args], env=env, cwd=self.dir, capture_output=True, text=True,
                           timeout=timeout)
        if check and p.returncode:
            raise RuntimeError(f"docker {args}: {p.stderr[-800:]}")
        return p

    def compose(self, *args, **kw):
        return self.docker("compose", "-f", "docker-compose-neo4j.yml", *args, **kw)

    def own_volumes(self):
        return [v for v in self.docker("volume", "ls", "-q").stdout.split() if v.startswith(PROJECT)]

    def up(self):
        self.compose("up", "-d", "--no-build", "neo4j")
        self.wait()

    def wait(self):
        for _ in range(180):
            if self.compose("exec", "-T", "neo4j", "cypher-shell", "-u", "neo4j", "-p", "demodemo", "RETURN 1",
                            check=False).returncode == 0:
                return
            time.sleep(1)
        raise RuntimeError("neo4j not ready: " + self.compose("logs", "--tail", "40", check=False).stdout[-2000:])

    def start(self):
        """The reader's program (Graphiti) connects; the database container is up."""
        self.wait()
        if not self.model:
            sys.path.insert(0, str(ROOT))
            from memlab.hosts import fake_model
            self.model = fake_model.serve(free_port(), str(self.T.dir / "model.jsonl"))
        url = f"http://127.0.0.1:{self.model.server_address[1]}/v1"
        env = self.T.env(GRAPHITI_TELEMETRY_ENABLED="false")
        self.h = Host(self.T.sandboxed([SHARED / "systems/graphiti/venv/bin/python", "-I", "-B", HERE,
                                        "host-graphiti", self.bolt, url]), env, self.T.dir / "work",
                      self.T.dir / "server.err")

    def stop(self):
        """Quit the program; the database itself is stopped by the page's `gr stop`."""
        if self.h:
            self.h.close()
        self.h = None

    def save(self, text):
        return self.h.call("save", text=text)

    def listed(self):
        return self.h.call("list")

    def search(self, query):
        return self.h.call("search", text=query)

    def lose(self):
        before = self.own_volumes()
        self.compose("down")
        self.docker("volume", "rm", self.volume)
        self.T.note("lose", removed_volume=self.volume, volumes_before=before)
        self.up()

    def remove(self):
        self.compose("down", "-v", check=False)
        for v in self.own_volumes():
            self.docker("volume", "rm", v, check=False)
        self.T.note("cleanup", volumes_left=self.own_volumes())


SYSTEMS = {"mem0": Mem0, "basic-memory": BasicMemory, "hindsight": Hindsight, "graphiti": Graphiti}


# ------------------------------------------------------------------ scenarios

def number(result):
    """The number Count printed, or None."""
    for r in reversed(result):
        out = r.get("out", "")
        if r.get("rc") != 0:
            continue
        m = (re.search(r'"total_(?:nodes|memory_units|memories)"\s*:\s*(\d+)', out) or
             re.search(r"\|\s*(\d+)\s*\|", out) or re.search(r"^\s*(\d+)\s*$", out))
        if m:
            return int(m[1])
    return None


def count(sh, T, lines, label):
    """Count as typed; if that gives no number and there is a comment line, once more without it (a declared repair)."""
    n = number(sh.type(label, lines, T.subs))
    if n is None and lines[0].startswith("#"):
        n = number(sh.type(label + " [repaired: comment line left out]", command(lines), T.subs))
    return n


def marker_text(system):
    return MARKER + (". The color of Blue Kettle is abcdefghij." if system == "graphiti" else "")


def digest(folders):
    out = {}
    for folder in folders:
        for p in sorted(Path(folder).rglob("*")):
            if p.is_file() and not p.is_symlink():
                out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def mark(texts, tokens):
    joined = "\n".join(texts)
    return sum(t in joined for t in tokens)


def fill(T, s, n=FACTS):
    tag = f"{T.system}{T.shell}{T.kind}{T.number}"
    tokens = []
    for i in range(n):
        token, text = fact(tag, i)
        s.save(text)
        tokens.append(token)
    s.save(marker_text(T.system))
    later = [fact(tag + "later", i) for i in range(LATER)]
    return tokens, later


def check_restored(T, s, sh, p, expected, tokens, later, label):
    """Count, listing, the marker through public search, a new save, Count."""
    time.sleep(3)
    counted = count(sh, T, p["count"], f"count ({label})")
    listed = s.listed()
    found = s.search("blue kettle")
    token, text = fact("new" + T.system + T.shell + T.kind, 0)
    try:
        s.save(text)
        new_save = token in "\n".join(s.listed())
    except Exception as e:
        new_save = repr(e)[:300]
    after = number(sh.type(f"count after a new save ({label})", command(p["count"]), T.subs))
    T.note("result", label=label, count_written_down=expected, count=counted, listed=len(listed),
           old_facts=f"{mark(listed, tokens)} of {len(tokens)}", marker_in_search=any(MARKER in f or "Blue Kettle" in f
                                                                                  for f in found),
           marker_in_listing=MARKER in "\n".join(listed), later_facts_back=f"{mark(listed, [t for t, _ in later])} of {LATER}",
           new_save=new_save, count_after_new_save=after)


def copy_phase(T, s, sh, p):
    """Fill, Count, quit, copy. -> (expected count, tokens, later)."""
    if T.system == "graphiti":
        s.up()
    s.start()
    tokens, later = fill(T, s)
    define(T, sh, p)
    running = count(sh, T, p["count"], "count while the program runs")
    T.note("count", when="running", value=running)
    if T.system != "hindsight":
        s.stop()
        if T.system != "graphiti":
            before = digest(s.folders())
            stopped = number(sh.type("count, program quit", command(p["count"]), T.subs))
            after = digest(s.folders())
            T.note("count", when="stopped", value=stopped,
                   files_changed_by_count=sorted({k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}))
            expected = stopped
        else:
            expected = running
    else:
        expected = running
    done = sh.type("copy", p["copy"], T.subs)
    T.note("copy", ok=all(r.get("rc") == 0 for r in done if not r["line"].startswith(("#", "<"))),
           expected_count=expected)
    time.sleep(2)  # a reader is slower than this; rsync compares whole seconds
    return expected, tokens, later


def save_later(T, s, later):
    if not getattr(s, "h", None) and not getattr(s, "m", None) and not getattr(s, "p", None):
        s.start()
    for _, text in later:
        s.save(text)
    listed = s.listed()
    T.note("later", saved=LATER, listed_now=len(listed))
    s.stop()


def move_away(T, s):
    if T.system == "graphiti":
        s.lose()
        return
    if T.system == "hindsight":
        T.note("pg0 after the server was quit", still_running=len(s.pidfiles()))
        s.stop_pg()
    lost = T.dir / "lost"
    lost.mkdir()
    for i, folder in enumerate(s.folders()):
        os.rename(folder, lost / f"{i}-{folder.name}")
    T.note("lose", moved_away=[str(f) for f in s.folders()])


def restore_phase(T, s, sh, p, expected, tokens, later, label, typed=False):
    if not typed:
        sh.type(f"restore ({label})", p["restore"], T.subs)
    if T.system == "graphiti":
        sh.type(f"count at once ({label})", p["count"], T.subs)
    if T.system == "hindsight":
        sh.type(f"count, server still stopped ({label})", command(p["count"]), T.subs)
        T.note("pg0 after the restore commands", still_running=len(s.pidfiles()))
    try:
        s.start()
    except Exception as e:
        T.note("result", label=label, start_after_restore_failed=str(e)[-1500:])
        return
    check_restored(T, s, sh, p, expected, tokens, later, label)


def define(T, sh, p, b=True, settings=True):
    """The Set lines a reader types: `B` and the system's own."""
    if b:
        sh.type("define B", page_blocks()["setup"], T.subs)
    if settings and p["set"]:
        sh.type("define Set", p["set"], T.subs)


def tree(folder):
    """What is in a folder: None if it is not there."""
    if not folder.exists():
        return None
    return {"files": sum(f.is_file() for f in folder.rglob("*")), "top": sorted(x.name for x in folder.iterdir())[:8]}


def stores(T, s):
    """The live folders and their -old neighbours."""
    if T.system not in ("mem0", "basic-memory"):
        return {}
    out = {}
    for f in s.folders():
        for g in (f, f.parent / (f.name + "-old")):
            out[g.name] = tree(g)
    return out


def backup_files(T):
    return {str(f.relative_to(T.home)): [f.stat().st_size, hashlib.sha256(f.read_bytes()).hexdigest()[:8]]
            for f in sorted(T.home.glob("memory-backup-*/**/*")) if f.is_file()}


def note_ids(T, i):
    return "facts/note " + hashlib.sha1(fact(f"{T.system}{T.shell}{T.kind}{T.number}", i)[1].encode()).hexdigest()[:10]


def scenario(T, s):
    cwd = s.dir if T.system == "graphiti" else T.dir / "work"
    p = parts(T.system)
    sh = Shell(T.shell, T, s.reader(), cwd)
    try:
        if T.kind in ("main", "folder", "lost"):
            expected, tokens, later = copy_phase(T, s, sh, p)
            save_later(T, s, later)
            if T.system == "graphiti":
                T.note("volumes before restore", volumes=s.own_volumes(), backup=backup_files(T))
            if T.kind == "lost":
                move_away(T, s)
            restore_phase(T, s, sh, p, expected, tokens, later, "store gone" if T.kind == "lost" else "over the existing store")
        elif T.kind == "copy2":
            expected, tokens, later = copy_phase(T, s, sh, p)
            save_later(T, s, later)
            deleted = []
            if T.system == "basic-memory":
                s.start()
                for i in range(10):
                    s.m.tool("bm_delete", {"project": "main", "identifier": note_ids(T, i)})
                s.stop()
                deleted = tokens[:10]
            if T.system == "hindsight":
                s.start()
            if T.system == "graphiti":
                s.start()
                second = count(sh, T, p["count"], "count before the second copy")
                s.stop()
            else:
                second = number(sh.type("count before the second copy", p["count"], T.subs))
            before = backup_files(T)
            sh.type("second copy into the same folder", p["copy"], T.subs)
            s.stop()
            T.note("backup folder", before=len(before), after=len(backup_files(T)),
                   changed=sorted(k for k, v in backup_files(T).items() if before.get(k) != v)[:12])
            sh.type("restore", p["restore"], T.subs)
            s.start()
            time.sleep(8 if T.system == "basic-memory" else 3)
            counted = count(sh, T, p["count"], "count after restore")
            listed = s.listed()
            T.note("result", label="second copy into the same folder", first_copy_count=expected,
                   count_before_second_copy=second, count=counted, listed=len(listed),
                   deleted_back=f"{mark(listed, deleted)} of {len(deleted)}" if deleted else None,
                   later_facts=f"{mark(listed, [t for t, _ in later])} of {LATER}")
        elif T.kind in ("newterm", "nob", "noset"):
            expected, tokens, later = copy_phase(T, s, sh, p)
            save_later(T, s, later)
            sh.close()
            sh = Shell(T.shell, T, s.reader(), cwd)  # days later: B, Q, gr and db are gone
            define(T, sh, p, b=T.kind == "noset", settings=T.kind == "nob")
            T.note("before restore", stores=stores(T, s), backup=len(backup_files(T)))
            sh.type(f"restore in a new terminal ({T.kind})", p["restore"], T.subs, timeout=90)
            T.note("after the restore attempt", stores=stores(T, s))
            if T.system == "graphiti":
                s.compose("up", "-d", "--no-build", "neo4j")
                s.wait()
                s.start()
                listed = s.listed()
                s.stop()
                T.note("live store after the attempt", listed=len(listed), of=FACTS + 1 + LATER)
            # the reader then sets everything and restores again
            define(T, sh, p)
            restore_phase(T, s, sh, p, expected, tokens, later, "retry with everything set")
            T.note("after the retry", stores=stores(T, s))
        elif T.kind == "twice":
            expected, tokens, later = copy_phase(T, s, sh, p)
            save_later(T, s, later)
            sh.type("restore (first)", p["restore"], T.subs)
            T.note("after the first restore", stores=stores(T, s))
            if T.system == "graphiti":
                s.wait()
            sh.type("restore (second)", p["restore"], T.subs)
            T.note("after the second restore", stores=stores(T, s),
                   nested={str(f.name): (f.parent / (f.name + "-old") / f.name).exists() for f in s.folders()}
                   if T.system in ("mem0", "basic-memory") else None)
            restore_phase(T, s, sh, p, expected, tokens, later, "after two restores", typed=True)
        elif T.kind == "paste":
            if T.system == "graphiti":
                s.up()
            s.start()
            tokens, later = fill(T, s)
            if T.system != "hindsight":
                s.stop()
            define(T, sh, p)
            T.note("paste", block="copy", **sh.paste(p["copy"], T.subs))
            T.note("backup after the pasted copy", files=len(backup_files(T)))
            if T.system == "graphiti":
                s.wait()
            save_later(T, s, later)
            T.note("paste", block="restore", **sh.paste(p["restore"], T.subs))
            try:
                if T.system == "graphiti":
                    s.wait()
                s.start()
                time.sleep(3)
                listed = s.listed()
                T.note("result", label="pasted blocks", old_facts=f"{mark(listed, tokens)} of {len(tokens)}",
                       later_facts_back=f"{mark(listed, [t for t, _ in later])} of {LATER}", listed=len(listed),
                       count=count(sh, T, p["count"], "count after pasted blocks"))
            except Exception as e:
                T.note("result", label="pasted blocks", start_failed=str(e)[-800:])
        elif T.kind == "down":
            expected, tokens, later = copy_phase(T, s, sh, p)
            save_later(T, s, later)
            all_before = len(s.docker("volume", "ls", "-q").stdout.split())
            sh.type("the reader runs down", ["gr down"], T.subs)
            sh.type("up after down, as the page says", ["gr up -d"], T.subs)
            s.wait()
            sh.type("restore after down", p["restore"], T.subs)
            sh.type("count after the restore attempt", p["count"], T.subs)
            T.note("volumes", all_before=all_before,
                   all_after=len(s.docker("volume", "ls", "-q").stdout.split()), own=s.own_volumes())
            s.up()
            s.start()
            listed = s.listed()
            T.note("result", label="restore after down, then up", listed=len(listed),
                   later_facts=f"{mark(listed, [t for t, _ in later])} of {LATER}")
    finally:
        sh.close()
        s.stop()


def one(spec):
    system, shell, kind, *number_ = spec.split(":")
    T = Trial(system, shell, kind, int(number_[0]) if number_ else 1)
    s = SYSTEMS[system](T)
    started = time.monotonic()
    T.note("start", substitutions=T.substitutions, page_sha256=hashlib.sha256(PAGE.read_bytes()).hexdigest()[:16])
    try:
        scenario(T, s)
    except Exception as e:
        import traceback
        T.note("trial broke (test, not page)", error=repr(e)[-1500:], at=traceback.format_exc()[-900:])
    finally:
        if system == "graphiti":
            s.remove()
        if system == "hindsight":
            s.stop_pg()
        T.note("end", seconds=round(time.monotonic() - started, 1))
        shutil.rmtree(T.dir, ignore_errors=True)  # read; only the records are kept


if __name__ == "__main__":
    what, args = sys.argv[1], sys.argv[2:]
    if what == "host-mem0":
        host_mem0(args[0])
    elif what == "host-graphiti":
        host_graphiti(int(args[0]), args[1])
    else:
        for spec in args:
            one(spec)
