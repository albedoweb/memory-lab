"""Hindsight (PyPI hindsight-api-slim), API server with its embedded PostgreSQL (pg0), no language model.

One server per run; a Client is one HTTP client of it. The tested process tree is the server and PostgreSQL, which
leaves the server's process group (each of its processes is a session of its own): kill() takes both.
Configuration and reasons: docs/adapters/hindsight.md.
"""
import atexit
import http.client
import json
import os
import signal
import socket
import subprocess
import time
from importlib.metadata import distributions
from pathlib import Path
from urllib.parse import quote, urlencode

from . import register
from ..adapter import Ack, Client, ClientError, StartError, System
from ..runner import lab_dir

HOST_SCRIPT = Path(__file__).resolve().parent.parent / "hosts" / "hindsight_host.py"
BANK = "memlab"
BANK_PATH = f"/v1/default/banks/{BANK}"
START_TIMEOUT = 180.0
MODEL_FOLDER = "models--BAAI--bge-small-en-v1.5"


def _folder(variable, default):
    return Path(os.environ.get(variable) or lab_dir() / default).expanduser().resolve()


def _processes():
    """pid -> (parent pid, state, command)"""
    out = subprocess.run(["/bin/ps", "-A", "-ww", "-o", "pid=,ppid=,stat=,command="],
                         capture_output=True, text=True, check=True).stdout
    found = {}
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            found[int(parts[0])] = (int(parts[1]), parts[2], parts[3])
    return found


def _segments():
    """System V shared memory: id -> key"""
    out = subprocess.run(["/usr/bin/ipcs", "-m"], capture_output=True, text=True, check=True).stdout
    return {int(p[1]): int(p[2], 16) for p in (line.split() for line in out.splitlines()) if p and p[0] == "m"}


class _Detached:
    """A process of the tree that is not our child (PostgreSQL), in the form Procs.adopt() takes."""

    def __init__(self, pid):
        self.pid = pid

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


@register
class Hindsight(System):
    name = "hindsight"
    promise_key = "hindsight"
    previous = "hindsight@1.3.3"
    reranker, needed_models = "rrf", (MODEL_FOLDER,)

    def __init__(self, run_dir, **kwargs):
        super().__init__(Path(run_dir).resolve(), **kwargs)
        self.install = _folder("MEMLAB_SYSTEMS", "systems") / "hindsight"
        self.models = _folder("MEMLAB_CACHE", "cache") / "hf"
        self.pgdata = self.data / "pg"
        self.api_port = self.pg_port = None
        self.server = None  # Popen of the running API server
        self.clients = 0
        self.bank_made = False
        self.shmem = set()  # (id, key) of the segments our PostgreSQL made
        atexit.register(self.remove_segments)

    def use(self, which):
        super().use(which)  # the launcher proves its paths again at every server start
        if self.server is not None:
            raise RuntimeError("the version cannot change under a running server")
        self.install = self.install.parent / self.installed_name()

    def version(self):
        sites = [str(p) for p in self.install.glob("lib/python*/site-packages")]
        found = {d.metadata["Name"].lower(): d.version for d in distributions(path=sites)}
        names = ("hindsight-api-slim", "pg0-embedded", "sentence-transformers", "torch")
        return ", ".join(f"{name} {found[name]}" for name in names)

    def prepare(self):
        super().prepare()
        for folder in self.needed_models:
            if not (self.models / "hub" / folder).is_dir():
                raise RuntimeError(f"{folder} is not in {self.models}")
        (self.run_dir / ".env").touch()  # the server loads the first .env upwards from its folder: this empty one
        self.api_port, self.pg_port = self._free_ports(2)
        database = (f"pg0://hindsight:{self.pg_port}?data_dir={quote(str(self.pgdata))}"
                    "&listen_addresses=127.0.0.1&unix_socket_directories=%20")
        self.env.update({
            "HINDSIGHT_API_DATABASE_URL": database,
            "HINDSIGHT_API_HOST": "127.0.0.1",
            "HINDSIGHT_API_PORT": str(self.api_port),
            "HINDSIGHT_API_LLM_PROVIDER": "none",
            "HINDSIGHT_API_RERANKER_PROVIDER": self.reranker,
            "HF_HOME": str(self.models),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "LITELLM_LOCAL_MODEL_COST_MAP": "True",
            "FASTMCP_CHECK_FOR_UPDATES": "off",
        })

    def _free_ports(self, n):
        found = []
        start = os.getpid() % len(self.ports)  # runs on one machine start looking at different places
        for port in [*self.ports[start:], *self.ports[:start]]:
            with socket.socket() as s:
                try:
                    s.bind(("127.0.0.1", port))
                except OSError:
                    continue
            found.append(port)
            if len(found) == n:
                return found
        raise RuntimeError("no free port")

    # the process tree
    def postmaster(self):
        """(pid, lines of postmaster.pid) of our running PostgreSQL, or (None, [])."""
        try:
            lines = (self.pgdata / "postmaster.pid").read_text().splitlines()
            pid = int(lines[0])
        except (OSError, ValueError, IndexError):
            return None, []
        command = _processes().get(pid, (0, "", ""))[2]
        if str(self.pgdata) not in command or "postgres" not in command:
            return None, []  # a stale file of a killed server
        return pid, lines

    def postgres_pids(self):
        """The postmaster and its children."""
        pid, _ = self.postmaster()
        if pid is None:
            return []
        return [pid, *(child for child, (parent, state, _) in _processes().items()
                       if parent == pid and not state.startswith("Z"))]

    def remember_segment(self, lines):
        if len(lines) > 6 and len(lines[6].split()) == 2:
            key, ident = (int(x) for x in lines[6].split())
            self.shmem.add((ident, key))

    def remove_segments(self):
        """Segments of our own dead PostgreSQL: by the id and key it wrote itself. After a kill the next start
        recycles the segment; this is for a run that ends without one."""
        if not self.shmem or self.postmaster()[0] is not None:
            return
        present = _segments()
        for ident, key in sorted(self.shmem):
            if present.get(ident) == key:
                subprocess.run(["/usr/bin/ipcrm", "-m", str(ident)], check=True)
                with open(self.run_dir / "shmem.log", "a", encoding="utf-8") as f:
                    f.write(f"removed leftover segment {ident}\n")

    def kill_tree(self):
        """SIGKILL to the server's group and to every PostgreSQL process, as when the whole tree loses power.
        Everything is frozen first, the server before the database, so nothing runs while we collect pids."""
        sent = time.monotonic()
        server = self.server
        if server is not None and server.poll() is None:
            os.killpg(server.pid, signal.SIGSTOP)
        postmaster, lines = self.postmaster()
        self.remember_segment(lines)
        if postmaster is not None:
            os.kill(postmaster, signal.SIGSTOP)
        database = self.postgres_pids()
        for pid in database[1:]:
            try:
                os.kill(pid, signal.SIGSTOP)
            except ProcessLookupError:
                pass
        for pid in database:
            self.procs.adopt(_Detached(pid))
        groups = ([server.pid] if server is not None else []) + database
        for group in groups:
            self.procs.signal_kill(group)
        for group in groups:
            self.procs.verify_dead(group)
        self.server, self.clients = None, 0
        return sent

    # server
    def http(self, method, path, body=None, timeout=30.0, connection=None):
        connection = connection or http.client.HTTPConnection("127.0.0.1", self.api_port, timeout=timeout)
        try:
            connection.request(method, path, None if body is None else json.dumps(body),
                               {"Content-Type": "application/json"})
            return self.answer(connection, timeout)
        except (OSError, http.client.HTTPException) as e:
            connection.close()
            raise ClientError(f"{method} {path}: {e!r}") from None

    def answer(self, connection, timeout):
        connection.sock.settimeout(timeout)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        if response.status != 200:
            raise ClientError(f"HTTP {response.status}: {data[:500].decode(errors='replace')}")
        return json.loads(data)

    def start_server(self, label):
        argv = [self.install / "bin" / "python", "-I", "-B", HOST_SCRIPT, self.run_dir]
        log = self.stderr_path(label)
        self.server = self.procs.start(argv, self.env, self.run_dir, log)
        deadline = time.monotonic() + START_TIMEOUT
        try:
            while True:
                if self.server.poll() is not None:
                    raise ClientError(f"the server stopped with exit code {self.server.returncode}")
                try:
                    self.http("GET", "/health", timeout=5.0)
                    break
                except ClientError as e:
                    if time.monotonic() > deadline:
                        raise ClientError(f"no healthy answer in {START_TIMEOUT:.0f} s: {e}") from None
                    time.sleep(0.2)
            postmaster, lines = self.postmaster()
            if postmaster is None:
                raise ClientError(f"no PostgreSQL of ours is running on {self.pgdata}")
            self.remember_segment(lines)
            binary = _processes()[postmaster][2].split(" -D ")[0]
            if not Path(binary).resolve().is_relative_to(self.run_dir):
                raise ClientError(f"PostgreSQL runs from {binary}, outside the run folder")
            if not self.bank_made:  # once: a later start must find the bank, not make a new one
                self.http("PUT", BANK_PATH, {})
                self.bank_made = True
        except ClientError as e:
            self.kill_tree()
            self.remove_segments()
            tail = log.read_bytes()[-2000:].decode(errors="replace")
            raise StartError(f"{e}; stderr: {tail}") from None

    def stop_server(self, timeout):
        """SIGTERM to the server, which stops PostgreSQL itself."""
        server, database = self.server, self.postgres_pids()
        os.kill(server.pid, signal.SIGTERM)
        try:
            code = server.wait(timeout)
        except subprocess.TimeoutExpired:
            self.kill_tree()
            raise ClientError("the server did not stop in time") from None
        deadline = time.monotonic() + 10.0
        while self.postmaster()[0] is not None and time.monotonic() < deadline:
            time.sleep(0.05)
        left = self.postmaster()[0]
        if left is not None:
            self.kill_tree()
            self.remove_segments()
            raise ClientError(f"PostgreSQL (pid {left}) was still running after the server stopped")
        self.procs.verify_dead(server.pid)
        running = _processes()
        stragglers = [p for p in database if p in running and str(self.run_dir) in running[p][2]]
        if stragglers:
            raise ClientError(f"PostgreSQL processes left: {stragglers}")
        self.server = None
        self.remove_segments()
        if code not in (0, -signal.SIGTERM):
            raise ClientError(f"the server stopped with exit code {code}")

    def open_client(self, label):
        if self.server is None:
            self.start_server(label)
        else:
            self.http("GET", "/health")
        self.clients += 1
        return HindsightClient(self)


@register
class HindsightReranked(Hindsight):
    """The same install with Hindsight's default local reranker: only the order of search results differs. For test 7."""
    name = "hindsight-rerank"
    reranker, needed_models = "local", (MODEL_FOLDER, "models--hindsight-ai--hs-rerank-1")

    def installed_name(self):
        return self.previous if self.which == "old" else "hindsight"


class HindsightClient(Client):
    def __init__(self, system):
        self.system = system
        self.pid = system.server.pid
        self._pending = None

    @staticmethod
    def _retain_body(fact, document):
        return {"items": [{"content": fact.sentence, "document_id": document}], "async": False}

    @staticmethod
    def _confirm(answer, document, started):
        now = time.monotonic()
        if answer.get("success") is not True or answer.get("items_count") != 1 or answer.get("async") is not False:
            return Ack(False, raw=answer, seconds=now - started, error=f"not confirmed: {answer}", answered_at=now)
        return Ack(True, document, answer, now - started, answered_at=now)

    def _retain(self, fact, document, timeout):
        started = time.monotonic()
        try:
            answer = self.system.http("POST", f"{BANK_PATH}/memories", self._retain_body(fact, document), timeout)
        except ClientError as e:
            return Ack(False, seconds=time.monotonic() - started, error=str(e), answered_at=time.monotonic())
        return self._confirm(answer, document, started)

    def save(self, fact, timeout):
        return self._retain(fact, f"fact-{fact.token}", timeout)

    def change(self, ack, new_fact, timeout):
        return self._retain(new_fact, ack.id, timeout)

    def delete(self, ack, timeout):
        started = time.monotonic()
        try:
            answer = self.system.http("DELETE", f"{BANK_PATH}/documents/{quote(ack.id)}", timeout=timeout)
            if answer.get("success") is not True:
                raise ClientError(f"not confirmed: {answer}")
        except ClientError as e:
            return Ack(False, seconds=time.monotonic() - started, error=str(e), answered_at=time.monotonic())
        now = time.monotonic()
        return Ack(True, ack.id, answer, now - started, answered_at=now)

    def search(self, query, k, timeout):
        answer = self.system.http("POST", f"{BANK_PATH}/memories/recall", {"query": query}, timeout)
        return [row["text"] for row in answer["results"]][:k]

    def listing(self, token, timeout=30.0):
        answer = self.system.http("GET", f"{BANK_PATH}/memories/list?" + urlencode({"q": token, "limit": 1000}),
                                  timeout=timeout)
        if answer["total"] > len(answer["items"]):
            raise ClientError("listing is not complete: the count would not be exact")
        return sum(token in row["text"] for row in answer["items"])

    def settle(self, timeout):
        """Wait until the bank has no pending and no processing operation."""
        deadline = time.monotonic() + timeout
        while True:
            busy = {status: self.system.http("GET", f"{BANK_PATH}/operations?status={status}&limit=1")["total"]
                    for status in ("pending", "processing")}
            if not any(busy.values()):
                return busy
            if time.monotonic() > deadline:
                raise ClientError(f"operations still open after {timeout:.0f} s: {busy}")
            time.sleep(0.1)

    def close(self, timeout=30.0):
        system = self.system
        if system.server is None or system.server.pid != self.pid:
            return
        system.clients -= 1
        if system.clients == 0:
            system.stop_server(timeout)

    def kill(self):
        return self.system.kill_tree()

    def begin_save(self, fact):
        started = time.monotonic()
        document = f"fact-{fact.token}"
        connection = http.client.HTTPConnection("127.0.0.1", self.system.api_port, timeout=30.0)
        try:
            connection.request("POST", f"{BANK_PATH}/memories", json.dumps(self._retain_body(fact, document)),
                               {"Content-Type": "application/json"})
            self._pending = (connection, document, started, None)
        except (OSError, http.client.HTTPException) as e:
            self._pending = (None, document, started, repr(e))

    def finish_save(self, timeout):
        connection, document, started, failed = self._pending
        if connection is None:
            return Ack(False, error=failed, answered_at=time.monotonic())
        try:
            answer = self.system.answer(connection, timeout)
        except ClientError as e:  # an error answer reached us
            return Ack(False, seconds=time.monotonic() - started, error=str(e), answered_at=time.monotonic())
        except (OSError, ValueError, http.client.HTTPException):
            connection.close()
            return None  # no complete answer reached the tester
        return self._confirm(answer, document, started)
