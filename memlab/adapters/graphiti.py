"""Graphiti (PyPI graphiti-core) on Neo4j Community from its tar file, with a Java runtime from its tar file.

One Neo4j server per run; a Client is one host process (memlab/hosts/graphiti_host.py) with the library in it. The
tested process tree is the host and the database: kill() takes both. The model is a fake one (memlab/hosts/fake_model.py)
served by a thread of the tester, so it is outside that tree. Configuration and reasons: docs/adapters/graphiti.md.
"""
import os
import re
import shutil
import signal
import socket
import subprocess
import time
from importlib.metadata import distributions
from pathlib import Path

from . import register
from ..adapter import ClientError, StartError, StdioClient, System
from ..hosts import fake_model
from ..procs import group_alive
from ..runner import lab_dir

HOST = Path(__file__).resolve().parent.parent / "hosts" / "graphiti_host.py"
START_TIMEOUT = 180.0


def _folder(variable, default):
    return Path(os.environ.get(variable) or lab_dir() / default).expanduser().resolve()


def _children(root):
    """Every descendant of a process: pid -> process group."""
    out = subprocess.run(["/bin/ps", "-A", "-o", "pid=,ppid=,pgid="], capture_output=True, text=True, check=True).stdout
    table = [tuple(int(x) for x in line.split()) for line in out.splitlines() if line.strip()]
    found, parents = {}, {root}
    while parents:
        step = {pid: pgid for pid, ppid, pgid in table if ppid in parents and pid not in found}
        found.update(step)
        parents = set(step)
    return found


class _Detached:
    """A process group we did not start ourselves, in the form Procs.adopt() takes."""

    def __init__(self, pid):
        self.pid = pid

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


@register
class Graphiti(System):
    name = "graphiti"
    promise_key = "graphiti"
    previous = "graphiti@0.32.1"  # only the library: the same Neo4j and Java serve both

    def __init__(self, run_dir, **kwargs):
        super().__init__(Path(run_dir).resolve(), **kwargs)
        self.install = _folder("MEMLAB_SYSTEMS", "systems") / "graphiti"
        self.neo4j_home = self.install / "neo4j"
        self.java_home = self.install / "jre" / "Contents" / "Home"
        self.venv = self.install / "venv"
        self.neo4j_data = self.data / "neo4j"
        self.conf = self.run_dir / "neo4j" / "conf"
        self.database = None  # Popen of the running Neo4j
        self.clients = 0
        self.bolt_port = None
        self.model = None

    def use(self, which):
        super().use(which)  # the host proves its paths again at every start
        if self.database is not None:
            raise RuntimeError("the version cannot change under a running database")
        self.venv = self.install.parent / self.installed_name() / "venv"

    def version(self):
        sites = [str(p) for p in self.venv.glob("lib/python*/site-packages")]
        found = {d.metadata["Name"].lower(): d.version for d in distributions(path=sites)}
        server = next(self.neo4j_home.glob("lib/neo4j-kernel-[0-9]*.jar")).stem.removeprefix("neo4j-kernel-")
        java = re.search(r'JAVA_VERSION="([^"]+)"', (self.java_home / "release").read_text())[1]
        return (f"graphiti-core {found['graphiti-core']}, neo4j driver {found['neo4j']}, "
                f"Neo4j Community {server}, Java {java}")

    def data_paths(self):
        return [self.neo4j_data]

    def prepare(self):
        super().prepare()
        previous = self.install.parent / self.previous
        for name, path, root in (("venv", self.install / "venv", self.install), ("Neo4j", self.neo4j_home, self.install),
                                 ("Java", self.java_home, self.install), ("old venv", previous / "venv", previous)):
            if not path.resolve().is_relative_to(root):
                raise RuntimeError(f"{name} {path} is outside the install folder {root}")
        self.bolt_port = self._free_port()
        self._write_config()
        model_port = self._free_port(taken={self.bolt_port})
        self.model = fake_model.serve(model_port, self.run_dir / "fake_model.jsonl")
        java = (f"-XX:-UsePerfData -Djava.io.tmpdir={self.home / 'tmp'} -Duser.home={self.home}")
        self.env.update({
            "GRAPHITI_TELEMETRY_ENABLED": "false",
            "MEMLAB_INSTALL": str(self.install),
            "MEMLAB_BOLT": f"bolt://127.0.0.1:{self.bolt_port}",
            "MEMLAB_MODEL_URL": f"http://127.0.0.1:{model_port}/v1",
            "JAVA_HOME": str(self.java_home),
            "NEO4J_HOME": str(self.neo4j_home),
            "NEO4J_CONF": str(self.conf),
            "JAVA_TOOL_OPTIONS": java,
        })

    def _write_config(self):
        """The distribution's configuration, with every writable folder moved into the run folder."""
        nothing_outside = self.run_dir / "neo4j"
        ours = {
            "server.directories.data": self.neo4j_data / "data",
            "server.directories.transaction.logs.root": self.neo4j_data / "transactions",
            "server.directories.logs": nothing_outside / "logs",
            "server.directories.run": nothing_outside / "run",
            "server.directories.import": nothing_outside / "import",
            "server.directories.plugins": nothing_outside / "plugins",
            "server.default_listen_address": "127.0.0.1",
            "server.bolt.listen_address": f"127.0.0.1:{self.bolt_port}",
            "server.bolt.advertised_address": f"127.0.0.1:{self.bolt_port}",
            "server.http.enabled": "false",
            "dbms.security.auth_enabled": "false",
            "dbms.usage_report.enabled": "false",
            "db.tx_log.preallocate": "false",
            "server.memory.heap.initial_size": "256m",
            "server.memory.heap.max_size": "512m",
            "server.memory.pagecache.size": "128m",
        }
        for key, value in ours.items():
            if isinstance(value, Path):
                value.mkdir(parents=True, exist_ok=True)
                if not value.resolve().is_relative_to(self.run_dir):
                    raise RuntimeError(f"{key} {value} is outside the run folder")
        shutil.copytree(self.neo4j_home / "conf", self.conf)
        shipped = (self.conf / "neo4j.conf").read_text().splitlines()
        kept = [line for line in shipped if line.strip() and not line.startswith("#")
                and line.split("=", 1)[0] not in ours]
        (self.conf / "neo4j.conf").write_text("\n".join(kept + [f"{k}={v}" for k, v in ours.items()]) + "\n")

    def _free_port(self, taken=()):
        start = (os.getpid() + len(taken) * 7) % len(self.ports)  # runs on one machine start at different places
        for port in [*self.ports[start:], *self.ports[:start]]:
            if port in taken:
                continue
            with socket.socket() as s:
                try:
                    s.bind(("127.0.0.1", port))
                except OSError:
                    continue
            return port
        raise RuntimeError("no free port")

    # database
    def database_groups(self):
        """The process group of Neo4j and any group a descendant of it moved into."""
        if self.database is None:
            return []
        groups = [self.database.pid]
        for pid, pgid in _children(self.database.pid).items():
            if pgid not in groups:
                self.procs.adopt(_Detached(pgid))
                groups.append(pgid)
        return groups

    def start_database(self, label):
        log = self.stderr_path(f"neo4j-{label}")
        with open(log, "ab") as out:
            self.database = subprocess.Popen(
                [str(self.neo4j_home / "bin" / "neo4j"), "console"], env=self.env, cwd=self.run_dir,
                stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
        self.procs.adopt(self.database)
        deadline = time.monotonic() + START_TIMEOUT
        while True:
            if self.database.poll() is not None:
                why = f"Neo4j stopped with exit code {self.database.returncode}"
            elif re.search(rb"INFO +Started\.", log.read_bytes()):
                return
            elif time.monotonic() > deadline:
                why = f"Neo4j did not start in {START_TIMEOUT:.0f} s"
            else:
                time.sleep(0.1)
                continue
            self.kill_database()
            raise StartError(f"{why}; log: {log.read_bytes()[-2000:].decode(errors='replace')}")

    def kill_database(self):
        for group in self.database_groups():
            self.procs.kill(group)
        self.database = None

    def stop_database(self, timeout):
        """SIGTERM, as `neo4j stop` does."""
        database, groups = self.database, self.database_groups()
        for group in groups:
            if group_alive(group):
                os.killpg(group, signal.SIGTERM)
        deadline = time.monotonic() + timeout
        try:
            code = database.wait(timeout)
            while any(group_alive(g) for g in groups):
                if time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired("neo4j", timeout)
                time.sleep(0.05)
        except subprocess.TimeoutExpired:
            self.kill_database()
            raise ClientError("Neo4j did not stop in time") from None
        for group in groups:
            self.procs.verify_dead(group)
        self.database = None
        if code not in (0, 143, -signal.SIGTERM):
            raise ClientError(f"Neo4j stopped with exit code {code}")

    def open_client(self, label):
        if self.database is None:
            self.start_database(label)
        elif self.database.poll() is not None:
            raise StartError(f"Neo4j is not running (exit code {self.database.returncode})")
        try:
            client = GraphitiClient(self, label)
        except ClientError:
            if self.clients == 0:
                self.kill_database()
            raise
        self.clients += 1
        return client


class GraphitiClient(StdioClient):
    searches_meaning = True

    def __init__(self, system, label):
        self.system = system
        self._open = False  # until the host is ready, kill() takes only the host: the database may serve another
        argv = [system.venv / "bin" / "python", "-I", "-B", HOST, system.run_dir]
        super().__init__(system.procs, argv, {**system.env, "MEMLAB_VENV": str(system.venv)}, system.run_dir, system.stderr_path(label),
                         start_timeout=120.0)
        self._open = True

    def change(self, ack, new_fact, timeout):
        raise NotImplementedError("no direct change: a newer episode, and the model decides what it invalidates")

    def search_meaning(self, query, k, timeout):
        return list(self.request("search_meaning", timeout, query=query, k=k))

    def kill(self):
        """SIGKILL to the host and to the database, as when the whole tree loses power. Both are frozen first."""
        system = self.system
        self.extra_pgids = []
        if not self._open or system.database is None:
            return super().kill()
        # the database first and with nothing in between: it must do no work after the moment of the kill
        sent = time.monotonic()
        for group in (system.database.pid, self.pid):
            if group_alive(group):
                os.killpg(group, signal.SIGSTOP)
        groups = system.database_groups()  # with any group a child moved into; this runs ps, so only now
        for group in groups[1:]:
            if group_alive(group):
                os.killpg(group, signal.SIGSTOP)
        self.extra_pgids = groups
        super().kill()
        system.database, system.clients = None, 0
        return sent

    def close(self, timeout=30.0):
        super().close(timeout)
        system = self.system
        system.clients -= 1
        if system.clients == 0 and system.database is not None:
            system.stop_database(timeout)
