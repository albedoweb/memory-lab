"""Mem0 open source (PyPI mem0ai), raw storage (infer=False), local embeddings, default local Qdrant and
SQLite history. Host: memlab/hosts/mem0_host.py. Configuration: docs/adapters/mem0.md."""
import os
from importlib.metadata import distributions
from pathlib import Path

from ..adapter import StdioClient, System
from ..runner import lab_dir
from . import register

HOST = Path(__file__).resolve().parent.parent / "hosts" / "mem0_host.py"
NOWHERE = "http://127.0.0.1:9/v1"


def _folder(variable, default):
    return Path(os.environ.get(variable) or lab_dir() / default).expanduser().resolve()


@register
class Mem0(System):
    name = "mem0"
    promise_key = "mem0"
    previous = "mem0@2.1.0"

    def __init__(self, run_dir, **kwargs):
        run = Path(run_dir).resolve()
        self.install = _folder("MEMLAB_SYSTEMS", "systems") / "mem0"
        super().__init__(run, env_extra={
            "MEM0_DIR": str(run / "data" / "mem0"),
            "MEM0_TELEMETRY": "False",
            "FASTEMBED_CACHE_PATH": str(_folder("MEMLAB_CACHE", "cache") / "fastembed"),
            "HF_HUB_OFFLINE": "1",
            # Mem0 builds its default OpenAI LLM client even when infer=False never uses it.
            "OPENAI_API_KEY": "sk-dummy-not-a-key",
            "OPENAI_BASE_URL": NOWHERE,
        }, **kwargs)

    def use(self, which):
        super().use(which)  # the host proves its paths again at every start
        self.install = self.install.parent / self.installed_name()

    def version(self):
        sites = [str(p) for p in self.install.glob("lib/python*/site-packages")]
        found = {d.metadata["Name"].lower(): d.version for d in distributions(path=sites)}
        return ", ".join(f"{name} {found[name]}" for name in ("mem0ai", "qdrant-client", "fastembed"))

    def open_client(self, label):
        argv = [self.install / "bin" / "python", "-I", "-B", HOST, self.run_dir]
        return StdioClient(self.procs, argv, self.env, self.run_dir, self.stderr_path(label), start_timeout=120.0)
