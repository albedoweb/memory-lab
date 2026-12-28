"""basic-memory (`basic-memory mcp`, stdio): one note per fact in the folder `facts` of the project `main`."""
import glob
import json
import os
import pwd
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import register
from ._mcp import McpClient, text_of
from .mcp_memory import systems_dir
from ..adapter import ClientError, StartError, System

PROJECT = "main"
FOLDER = "facts"

# Runs in the system's own Python with the environment of the tested processes; writes nothing.
_DRY_RUN = """
import json, os
from pathlib import Path
from basic_memory.config import APP_DATABASE_NAME, BasicMemoryConfig, resolve_data_dir
from basic_memory.config_models import default_fastembed_cache_dir
config = BasicMemoryConfig()
data = resolve_data_dir()
print(json.dumps({"home": str(Path.home()), "config_dir": str(data),
    "database": str(data / APP_DATABASE_NAME), "database_url": config.database_url,
    "cache": default_fastembed_cache_dir(), "env": config.env,
    "projects": {n: p.path for n, p in config.projects.items()}}))
"""


def default_paths():
    """The program's default folders: a run must not touch an existing installation on the machine."""
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    return [home / ".basic-memory", home / "basic-memory"]


class BasicMemory(System):
    name = "basic-memory"
    promise_key = "basic-memory"
    previous = "basic-memory@1.0.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.run_dir = self.run_dir.resolve()
        self.home, self.data = self.run_dir / "home", self.run_dir / "data"
        self.install = systems_dir() / "basic-memory"
        self.cache_source = Path(os.environ.get("MEMLAB_FASTEMBED_CACHE")
                                 or systems_dir().parent / "cache" / "fastembed").expanduser()
        self.config_dir, self.notes = self.data / "config", self.data / "notes"
        self.cache = self.home / "fastembed"
        self.env.update({
            "HOME": str(self.home), "TMPDIR": str(self.home / "tmp"),
            "BASIC_MEMORY_CONFIG_DIR": str(self.config_dir), "BASIC_MEMORY_HOME": str(self.notes),
            "BASIC_MEMORY_NO_PROMOS": "1", "BASIC_MEMORY_AUTO_UPDATE": "false",
            "FASTEMBED_CACHE_PATH": str(self.cache), "HF_HUB_OFFLINE": "1"})
        self.titles = {}  # token -> subject, of every save that was sent
        self.resolved = None

    def use(self, which):
        """The other install, with its paths proven again by its own code before anything of it is started."""
        super().use(which)
        self.install = systems_dir() / self.installed_name()
        if self.resolved is not None:
            self.resolved = None
            self.check_paths()

    def version(self):
        found = glob.glob(str(self.install / "lib/python*/site-packages/basic_memory-*.dist-info/METADATA"))
        if len(found) != 1:
            raise RuntimeError(f"expected one basic-memory install in {self.install}, found {found}")
        return re.search(r"^Version: (.+)$", Path(found[0]).read_text(), re.M).group(1)

    def command(self, *args):
        """The program under a macOS sandbox that denies it the default folders, whatever it resolves."""
        deny = " ".join(f"(subpath {json.dumps(str(p))})" for p in default_paths())
        return ["/usr/bin/sandbox-exec", "-p", f"(version 1)(allow default)(deny file* {deny})", *args]

    def prepare(self):
        super().prepare()
        for folder in (self.config_dir, self.notes):
            folder.mkdir(parents=True, exist_ok=True)
        if not self.cache.exists():  # a private copy (APFS clone): the program may write there
            subprocess.run(["/bin/cp", "-cR", str(self.cache_source), str(self.cache)], check=True)
        self.check_paths()

    def check_paths(self):
        """Dry run: refuse to start unless config, database, notes and cache resolve inside the run folder."""
        if "BASIC_MEMORY_ENV" in self.env:
            raise RuntimeError("BASIC_MEMORY_ENV must not be set")
        out = subprocess.run(self.command(str(self.install / "bin/python"), "-I", "-c", _DRY_RUN),
                             env=self.env, cwd=self.run_dir, capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            raise RuntimeError(f"basic-memory dry run failed: {out.stderr[-2000:]}")
        resolved = json.loads(out.stdout.strip().splitlines()[-1])
        paths = [resolved[k] for k in ("home", "config_dir", "database", "cache")]
        paths += resolved["projects"].values()
        outside = [p for p in paths if not Path(p).resolve().is_relative_to(self.run_dir)]
        if outside or resolved["database_url"] or PROJECT not in resolved["projects"] or resolved["env"] == "test":
            raise RuntimeError(f"basic-memory refused: not isolated in {self.run_dir}: {resolved}")
        self.resolved = resolved

    def open_client(self, label):
        if self.resolved is None:
            raise RuntimeError("prepare() did not prove the paths")
        client = BasicMemoryClient(self, label, self.command(str(self.install / "bin/basic-memory"), "mcp"))
        missing = {"bm_write", "bm_read", "bm_search", "bm_list", "bm_delete"} - set(client.tools)
        if missing:
            client.kill()
            raise StartError(f"tools missing: {sorted(missing)}")
        return client

    def truth_paths(self):
        return [self.notes]


class BasicMemoryClient(McpClient):
    searches_meaning = True

    def title(self, fact):
        return f"{fact.attribute} of {fact.subject}"

    def save_call(self, fact, overwrite=False):
        self.system.titles[fact.token] = fact.subject
        arguments = {"project": PROJECT, "title": self.title(fact), "directory": FOLDER, "content": fact.sentence}
        if overwrite:
            arguments["overwrite"] = True
        return "bm_write", arguments

    def saved(self, fact, result):
        """A success answer starts with "Created <file path>" (or "Updated <file path>"), then title,
        permalink and checksum lines."""
        text = text_of(result)
        headline = re.match(r"(?:Created|Updated) (.+\.md)\n", text)
        if not headline or not re.search(r"^permalink: \S", text, re.M):
            raise ClientError(f"the note was not written: {text[:1000]}")
        return headline.group(1)

    def _json(self, tool, arguments, timeout):
        result = self.tool(tool, {**arguments, "output_format": "json"}, timeout)
        try:
            return json.loads(text_of(result))
        except ValueError:
            raise ClientError(f"unreadable answer to {tool}: {text_of(result)[:500]}") from None

    def search(self, query, k, timeout, **arguments):
        """One text per result, in rank order: everything the result carries (title, matched text, content)."""
        answer = self._json("bm_search", {"project": PROJECT, "query": query, "page_size": k, **arguments},
                            timeout)
        if "results" not in answer:
            raise ClientError(f"unexpected answer to bm_search: {json.dumps(answer)[:500]}")
        return [json.dumps(r) for r in answer["results"][:k]]

    def search_meaning(self, query, k, timeout):
        """bm_search with mode="semantic": vector retrieval only, default similarity floor (0.55).

        Code, mcp/tools/ranked_search.py, bm_search: `mode: ... Field(validation_alias=AliasChoices("mode",
        "search_type"), description="Search mode.")`; mcp/tools/search.py: `elif search_type in ("vector",
        "semantic"): ... search_query.retrieval_mode = SearchRetrievalMode.VECTOR`.
        Documentation, man/man3/bm-search(3).md: "`mode` picks `hybrid` (the default when semantic search is
        available), `text`, `semantic`, `title` or `permalink`"."""
        return self.search(query, k, timeout, mode="semantic")

    def listing(self, token, timeout=30.0):
        """Exact read: list the folder (by the subject's name when the token was saved in this run),
        read every listed note, count the notes that hold the token."""
        deadline = time.monotonic() + timeout
        subject = self.system.titles.get(token)
        paths, page = [], 1
        while True:
            arguments = {"project": PROJECT, "path": FOLDER, "page": page, "page_size": 100}
            if subject:
                arguments["glob"] = f"*{subject}*"
            answer = self._json("bm_list", arguments, max(0.1, deadline - time.monotonic()))
            paths += [n["file_path"] for n in answer["nodes"] if n["type"] == "file"]
            if not answer.get("has_more"):
                break
            page += 1
        count = 0
        for path in paths:
            note = self._json("bm_read", {"project": PROJECT, "identifier": path},
                              max(0.1, deadline - time.monotonic()))
            count += token in (note.get("content") or "")
        return count

    def delete(self, ack, timeout):
        def call():
            answer = self._json("bm_delete", {"project": PROJECT, "identifier": ack.id}, timeout)
            if answer.get("action") != "deleted":
                raise ClientError(f"not deleted: {json.dumps(answer)[:500]}")
            return ack.id, json.dumps(answer)
        return self._ack(call)

    def change(self, ack, new_fact, timeout):
        """The documented way: bm_write of the same note with overwrite=true."""
        def call():
            tool, arguments = self.save_call(new_fact, overwrite=True)
            result = self.tool(tool, arguments, timeout)
            return self.saved(new_fact, result), text_of(result)
        return self._ack(call)

    def settle(self, timeout):
        """`basic-memory status --wait`: a second process on the same store (it only observes). Its own wait
        is 2 s short of the limit; the kill comes 10 s after the limit, so that the program's start-up does not
        eat the wait and it can still report what is pending."""
        system = self.system
        argv = system.command(str(system.install / "bin/basic-memory"), "status", "--project", PROJECT,
                              "--wait", "--timeout", str(max(1.0, timeout - 2)), "--json")
        proc = system.procs.start(argv, system.env, system.run_dir, system.stderr_path("settle"))
        try:
            out = proc.communicate(timeout=timeout + 10)[0].decode(errors="replace")
        except subprocess.TimeoutExpired:
            system.procs.kill(proc.pid)
            raise ClientError("status --wait did not finish in time") from None
        system.procs.verify_dead(proc.pid)
        try:
            answer = json.loads(out[out.index("{"):])
            phase = answer["readiness"]["phase"]
        except (ValueError, KeyError, TypeError):
            raise ClientError(f"status --wait, exit {proc.returncode}: {out[-1000:]}") from None
        if proc.returncode != 0 or phase != "idle":
            stages = {s["name"]: f"{s['pending']}/{s['total']} pending" for s in answer["readiness"]["stages"]}
            raise ClientError(f"not settled, exit {proc.returncode}, phase {phase}: {stages}")
        return answer["readiness"]


register(BasicMemory)
