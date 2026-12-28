"""What every tested system implements, plus a base client for a JSON-lines host over stdio."""
import json
import os
import select
import time
from dataclasses import dataclass
from pathlib import Path

from .procs import Procs, clean_env


class ClientError(Exception):
    """The system answered with an error, timed out or died. Always recorded, never swallowed."""


class StartError(ClientError):
    """A client could not start; the message carries the stderr tail."""


@dataclass
class Ack:
    ok: bool
    id: object = None
    raw: object = None
    seconds: float = 0.0
    error: str = ""
    answered_at: float = 0.0  # monotonic time the answer reached the tester


class System:
    """One per run. Subclasses set `name`, `promise_key` and implement version() and open_client()."""

    name = "?"
    promise_key = "?"
    previous = None  # test 6: the folder of the previous version under the systems folder; None: there is none
    which = "new"  # test 6: "old" or "new", see use()

    def __init__(self, run_dir, ports=range(47100, 47200), procs=None, env_extra=None):
        self.run_dir = Path(run_dir)
        self.ports = ports
        self.procs = procs or Procs()
        self.home = self.run_dir / "home"
        self.data = self.run_dir / "data"
        self.env = clean_env(self.home, env_extra)
        self._started = 0

    def version(self):
        raise NotImplementedError("read it from the installed package")

    def prepare(self):
        for folder in (self.home / "tmp", self.data, self.run_dir / "stderr"):
            folder.mkdir(parents=True, exist_ok=True)

    def open_client(self, label):
        raise NotImplementedError

    def use(self, which):
        """Test 6: the next clients run the previous ("old") or the current ("new") version on the same data.
        Called with no client open. A system without a previous version runs the same program."""
        self.which = which

    def installed_name(self):
        """The folder of the selected version under the systems folder."""
        return self.previous if self.which == "old" and self.previous else self.name

    def data_paths(self):
        return [self.data]

    def truth_paths(self):
        """The documented place of truth (for example the folder of Markdown files), inside data_paths()."""
        return self.data_paths()

    def query_for(self, fact):
        """The search query for a fact. A system whose documented search is a substring match may return
        the subject name. Never the token."""
        return fact.question

    def stderr_path(self, label):
        self._started += 1
        return self.run_dir / "stderr" / f"{label}-{self._started}.log"


class Client:
    """One process (group) through which the tester talks to the system.

    save/delete/change return Ack(ok=False) on any failure; search/search_meaning/listing/settle/close raise
    ClientError.
    """

    pid = None
    searches_meaning = False  # True: search_meaning() is implemented (search by embeddings alone)

    def save(self, fact, timeout): raise NotImplementedError
    def search(self, query, k, timeout): raise NotImplementedError
    def listing(self, token, timeout=30.0): raise NotImplementedError

    def search_meaning(self, query, k, timeout):
        """Search by embeddings alone, same return as search(). Asked for only if searches_meaning."""
        raise NotImplementedError("search by meaning is not supported")

    def delete(self, ack, timeout): raise NotImplementedError
    def change(self, ack, new_fact, timeout): raise NotImplementedError
    def settle(self, timeout): raise NotImplementedError
    def close(self, timeout=30.0): raise NotImplementedError

    def kill(self):
        """SIGKILL, verified dead. Returns the monotonic time the signal was sent."""
        raise NotImplementedError

    def begin_save(self, fact):
        """Send a save without waiting for the answer."""
        raise NotImplementedError

    def finish_save(self, timeout):
        """The answer to begin_save as an Ack, or None if none ever arrived."""
        raise NotImplementedError


class StdioClient(Client):
    """A host process speaking JSON lines. Request {"id","op",...}; answer {"id","ok","result"|"error"};
    the host first prints {"ready": true}. For another protocol override encode, decode and handshake."""

    def __init__(self, procs, argv, env, cwd, stderr_path, start_timeout=60.0, extra_pgids=()):
        self.procs = procs
        self.stderr_path = Path(stderr_path)
        self.extra_pgids = list(extra_pgids)
        self._buffer = b""
        self._next = 0
        self._pending = None
        self._proc = procs.start(argv, env, cwd, stderr_path)
        self.pid = self._proc.pid
        try:
            self.handshake(time.monotonic() + start_timeout)
        except ClientError as e:
            self.kill()
            tail = self.stderr_path.read_bytes()[-2000:].decode(errors="replace")
            raise StartError(f"{e}; stderr: {tail}") from None

    # protocol, overridable
    def handshake(self, deadline):
        message = self.read_message(deadline)
        if not message.get("ready"):
            raise ClientError(f"unexpected first line: {message}")

    def encode(self, rid, op, args):
        return {"id": rid, "op": op, **args}

    def decode(self, message):
        """(request id, ok, result, error text)"""
        return message.get("id"), bool(message.get("ok")), message.get("result"), str(message.get("error", ""))

    # transport
    def send_message(self, message):
        data = (json.dumps(message) + "\n").encode()
        try:
            while data:
                data = data[os.write(self._proc.stdin.fileno(), data):]
        except (OSError, ValueError) as e:
            raise ClientError(f"cannot send: {e!r} (exit code {self._proc.poll()})") from None

    def read_message(self, deadline):
        fd = self._proc.stdout.fileno() if not self._proc.stdout.closed else None
        while b"\n" not in self._buffer:
            if fd is None:
                raise ClientError("stream closed")
            if not select.select([fd], [], [], max(0.0, deadline - time.monotonic()))[0]:
                raise ClientError("timeout")
            block = os.read(fd, 65536)
            if not block:
                raise ClientError(f"process closed its output (exit code {self._proc.poll()})")
            self._buffer += block
        line, self._buffer = self._buffer.split(b"\n", 1)
        try:
            message = json.loads(line)
        except ValueError:
            message = None
        if not isinstance(message, dict):
            raise ClientError(f"not a JSON object: {line[:200]!r}")
        return message

    def _send(self, op, args):
        self._next += 1
        self.send_message(self.encode(self._next, op, args))
        return self._next

    def _receive(self, rid, deadline):
        while True:
            message = self.read_message(deadline)
            got, ok, result, error = self.decode(message)
            if got != rid:
                continue  # late answer to a request that already timed out
            if not ok:
                raise ClientError(f"error answer: {error or message}")
            return result

    def request(self, op, timeout, **args):
        return self._receive(self._send(op, args), time.monotonic() + timeout)

    def _ack(self, started, call):
        try:
            result = call()
        except ClientError as e:
            now = time.monotonic()
            return Ack(False, seconds=now - started, error=str(e), answered_at=now)
        now = time.monotonic()
        ident = result.get("id") if isinstance(result, dict) else result
        return Ack(True, ident, result, now - started, answered_at=now)

    # operations
    def save(self, fact, timeout):
        return self._ack(time.monotonic(), lambda: self.request("save", timeout, **fact.as_dict()))

    def delete(self, ack, timeout):
        return self._ack(time.monotonic(), lambda: self.request("delete", timeout, record=ack.id))

    def change(self, ack, new_fact, timeout):
        return self._ack(time.monotonic(),
                         lambda: self.request("change", timeout, record=ack.id, **new_fact.as_dict()))

    def search(self, query, k, timeout):
        return list(self.request("search", timeout, query=query, k=k))

    def listing(self, token, timeout=30.0):
        return int(self.request("listing", timeout, token=token))

    def settle(self, timeout):
        return self.request("settle", timeout)

    def begin_save(self, fact):
        started = time.monotonic()
        try:
            self._pending = (self._send("save", fact.as_dict()), started, None)
        except ClientError as e:
            self._pending = (None, started, str(e))

    def finish_save(self, timeout):
        rid, started, failed = self._pending
        if rid is None:
            return Ack(False, error=failed, answered_at=time.monotonic())
        try:
            message = self.read_message(time.monotonic() + timeout)
            while self.decode(message)[0] != rid:
                message = self.read_message(time.monotonic() + timeout)
        except ClientError:
            return None  # no complete answer reached the tester
        _, ok, result, error = self.decode(message)
        now = time.monotonic()
        if not ok:
            return Ack(False, seconds=now - started, error=f"error answer: {error}", answered_at=now)
        ident = result.get("id") if isinstance(result, dict) else result
        return Ack(True, ident, result, now - started, answered_at=now)

    def _drain(self, deadline):
        """Keep what the process had already written, up to end of stream."""
        fd = self._proc.stdout.fileno()
        while select.select([fd], [], [], max(0.0, deadline - time.monotonic()))[0]:
            block = os.read(fd, 65536)
            if not block:
                return True
            self._buffer += block
        return False

    def _shut(self):
        self._proc.stdin.close()
        self._proc.stdout.close()

    def close(self, timeout=30.0):
        deadline = time.monotonic() + timeout
        try:
            self.send_message(self.encode(0, "close", {}))
            self._proc.stdin.close()
            if not self._drain(deadline):
                raise ClientError("did not stop in time")
            code = self._proc.wait(max(0.1, deadline - time.monotonic()))
            if code != 0:
                raise ClientError(f"stopped with exit code {code}")
        except Exception as e:
            self.kill()
            raise ClientError(f"graceful stop failed: {e}") from None
        self._shut()  # what was already read stays in the buffer for finish_save

    def kill(self):
        groups = [self.pid, *self.extra_pgids]
        sent = [self.procs.signal_kill(g) for g in groups if g is not None]
        if not self._proc.stdout.closed:
            self._drain(time.monotonic() + 5.0)
            self._shut()
        for group in groups:
            self.procs.verify_dead(group)
        return sent[0]
