"""The toy stores as systems behind the adapter interface."""
import sys
from pathlib import Path

from memlab import adapters
from memlab.adapter import StdioClient, System

SCRIPT = Path(__file__).with_name("toy_store.py")
MODES = ["correct", "lazy", "early", "tear", "rewrite", "late", "never", "keepsearch", "resurrect", "twice",
         "unranked", "forgets", "stuck", "vague", "solo", "solosave", "unique",
         "keepold", "earlychange", "upgradeloses", "small", "nochange"]


class MeaningClient(StdioClient):
    searches_meaning = True

    def search_meaning(self, query, k, timeout):
        return list(self.request("meaning", timeout, query=query, k=k))


class NoChangeClient(StdioClient):
    def change(self, ack, new_fact, timeout):
        raise NotImplementedError("the toy has no direct change")


class Toy(System):
    mode = "correct"
    promise_key = "toy"

    previous = "toy-0"

    def version(self):
        return "toy-0" if self.which == "old" else "toy-1"

    def truth_paths(self):
        return [self.data / "store.log"]

    def open_client(self, label):
        argv = [sys.executable, "-I", SCRIPT, self.mode, self.data, self.which]
        client = {"vague": MeaningClient, "nochange": NoChangeClient}.get(self.mode, StdioClient)
        return client(self.procs, argv, self.env, self.run_dir, self.stderr_path(label), start_timeout=20)


for _mode in MODES:
    adapters.register(type(f"Toy_{_mode}", (Toy,), {"name": f"toy-{_mode}", "mode": _mode}))
