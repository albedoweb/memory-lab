"""A small MCP client over stdio (one JSON-RPC message per line) and the adapter client built on it.

The process is started by the caller (memlab.procs: own process group, clean environment, stderr in a file).
"""
import json
import os
import signal
import subprocess
import threading
import time

from ..adapter import Ack, Client, ClientError, StartError

PROTOCOL = "2025-06-18"


class McpStdio:
    """JSON-RPC over the pipes of a started process. A reader thread collects answers by id."""

    def __init__(self, proc):
        self.proc = proc
        self.stray = []  # output lines that are not JSON objects
        self._answers = {}
        self._next = 0
        self._eof = False
        self._changed = threading.Condition()
        self._writing = threading.Lock()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        fd, buffer = self.proc.stdout.fileno(), b""
        try:
            while block := os.read(fd, 65536):
                buffer += block
                *lines, buffer = buffer.split(b"\n")
                for line in lines:
                    self._accept(line)
        except OSError:
            pass
        finally:
            with self._changed:
                self._eof = True
                self._changed.notify_all()

    def _accept(self, line):
        try:
            message = json.loads(line)
        except ValueError:
            message = None
        if not isinstance(message, dict):
            self.stray.append(line[:500])
        elif "method" in message:
            if "id" in message:  # a request from the server
                reply = ({"result": {}} if message["method"] == "ping"
                         else {"error": {"code": -32601, "message": "not supported"}})
                try:
                    self._send({"jsonrpc": "2.0", "id": message["id"], **reply})
                except ClientError:
                    pass
        else:
            with self._changed:
                self._answers[message.get("id")] = (message, time.monotonic())
                self._changed.notify_all()

    def _send(self, message):
        data = (json.dumps(message) + "\n").encode()
        with self._writing:
            try:
                while data:
                    data = data[os.write(self.proc.stdin.fileno(), data):]
            except (OSError, ValueError) as e:
                raise ClientError(f"cannot send: {e!r} (exit code {self.proc.poll()})") from None

    def begin(self, method, params):
        """Send a request without waiting; returns its id."""
        self._next += 1
        rid = self._next
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return rid

    def begin_tool(self, name, arguments):
        return self.begin("tools/call", {"name": name, "arguments": arguments})

    def wait(self, rid, timeout):
        """(result, monotonic time it arrived). ClientError on an error answer, end of stream or timeout."""
        deadline = time.monotonic() + timeout
        with self._changed:
            while rid not in self._answers:
                if self._eof:
                    raise ClientError(f"process closed its output (exit code {self.proc.poll()})")
                left = deadline - time.monotonic()
                if left <= 0:
                    raise ClientError("timeout")
                self._changed.wait(left)
            message, arrived = self._answers.pop(rid)
        if "error" in message:
            raise ClientError(f"protocol error: {message['error']}")
        return message.get("result") or {}, arrived

    def request(self, method, params, timeout):
        return self.wait(self.begin(method, params), timeout)[0]

    def initialize(self, timeout):
        result = self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                             "clientInfo": {"name": "memlab", "version": "0"}}, timeout)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def close_stdin(self):
        with self._writing:
            try:
                self.proc.stdin.close()
            except OSError:
                pass

    def drain(self, timeout=5.0):
        """After the process is gone: keep what it had already written."""
        self._reader.join(timeout)


def text_of(result):
    return "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")


def descendants(pid):
    """[(pid, pgid)] of all living descendants of a process."""
    out = subprocess.run(["/bin/ps", "-A", "-o", "pid=,ppid=,pgid="], capture_output=True, text=True,
                         check=True).stdout
    rows = [tuple(map(int, line.split())) for line in out.splitlines() if line.strip()]
    found, parents = [], {pid}
    while parents:
        children = [(p, g) for p, parent, g in rows if parent in parents]
        found += children
        parents = {p for p, _ in children}
    return found


class McpClient(Client):
    """Adapter client of an MCP server. Subclasses implement the calls:
    save_call(fact) -> (tool, arguments); saved(fact, result) -> record id, or raise ClientError."""

    def __init__(self, system, label, argv, start_timeout=60.0):
        self.system = system
        self.stderr_path = system.stderr_path(label)
        proc = system.procs.start(argv, system.env, system.run_dir, self.stderr_path)
        self.pid = proc.pid
        self.mcp = McpStdio(proc)
        self.children = []  # (pid, pgid) seen at the last stop
        self._pending = None
        try:
            deadline = time.monotonic() + start_timeout
            self.server_info = self.mcp.initialize(start_timeout)
            self.tools = {t["name"]: t for t in
                          self.mcp.request("tools/list", {}, max(1.0, deadline - time.monotonic()))["tools"]}
        except ClientError as e:
            self.kill()
            tail = self.stderr_path.read_bytes()[-2000:].decode(errors="replace")
            raise StartError(f"{e}; stderr: {tail}") from None

    def _result(self, tool, result):
        if result.get("isError"):
            raise ClientError(f"{tool} isError: {text_of(result)[:2000]}")
        return result

    def tool(self, name, arguments, timeout):
        """The result of one tool call; an isError answer is a ClientError."""
        rid = self.mcp.begin_tool(name, arguments)
        return self._result(name, self.mcp.wait(rid, timeout)[0])

    def _ack(self, call):
        started = time.monotonic()
        try:
            ident, raw = call()
        except ClientError as e:
            now = time.monotonic()
            return Ack(False, error=str(e), seconds=now - started, answered_at=now)
        now = time.monotonic()
        return Ack(True, ident, raw, now - started, answered_at=now)

    def save(self, fact, timeout):
        def call():
            tool, arguments = self.save_call(fact)
            result = self.tool(tool, arguments, timeout)
            return self.saved(fact, result), text_of(result)
        return self._ack(call)

    def begin_save(self, fact):
        started = time.monotonic()
        tool, arguments = self.save_call(fact)
        try:
            self._pending = (self.mcp.begin_tool(tool, arguments), fact, tool, started, "")
        except ClientError as e:
            self._pending = (None, fact, tool, started, str(e))

    def finish_save(self, timeout):
        rid, fact, tool, started, failed = self._pending
        if rid is None:
            return Ack(False, error=failed, answered_at=time.monotonic())
        self._pending = None
        try:
            result, arrived = self.mcp.wait(rid, timeout)
        except ClientError as e:
            if "protocol error" not in str(e):
                return None  # no complete answer reached the tester
            return Ack(False, error=str(e), answered_at=time.monotonic())
        try:
            ident = self.saved(fact, self._result(tool, result))
        except ClientError as e:
            return Ack(False, error=str(e), seconds=arrived - started, answered_at=arrived)
        return Ack(True, ident, text_of(result), arrived - started, answered_at=arrived)

    def close(self, timeout=30.0):
        """The graceful stop of a stdio server: wait for a pending answer, close stdin, wait for exit."""
        deadline = time.monotonic() + timeout
        if self._pending and self._pending[0] is not None:
            rid = self._pending[0]
            with self.mcp._changed:  # leave the answer for finish_save
                self.mcp._changed.wait_for(lambda: rid in self.mcp._answers or self.mcp._eof, timeout)
        self.children = descendants(self.pid)
        self.mcp.close_stdin()
        try:
            code = self.mcp.proc.wait(max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            self.kill()
            raise ClientError("graceful stop failed: still running after stdin was closed") from None
        self.mcp.drain()
        self.mcp.proc.stdout.close()
        if code != 0:
            raise ClientError(f"stopped with exit code {code}")

    def kill(self):
        """SIGKILL to the process group and to children outside it; verified dead.
        The group is frozen first: listing the children runs ps (about 20 ms), and the server must do no work meanwhile.
        Returns the moment of the freeze."""
        sent = time.monotonic()
        if self.mcp.proc.poll() is None:
            os.killpg(self.pid, signal.SIGSTOP)
        self.children = descendants(self.pid)
        self.system.procs.signal_kill(self.pid)
        for pid, pgid in self.children:
            if pgid != self.pid:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        self.mcp.drain()
        self.system.procs.verify_dead(self.pid)
        self.mcp.close_stdin()
        if not self.mcp.proc.stdout.closed:
            self.mcp.proc.stdout.close()
        return sent
