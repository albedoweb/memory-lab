"""Files of a run folder: JSON lines, written by the tester outside the system's data folder."""
import json
import os
import threading
import time
from pathlib import Path


class RunLog:
    def __init__(self, run_dir):
        self.dir = Path(run_dir)
        self._lock = threading.Lock()

    def add(self, name, row, fsync=False):
        row = {"t": time.monotonic(), **row}
        with self._lock, open(self.dir / f"{name}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
            f.flush()
            if fsync:
                os.fsync(f.fileno())
        return row


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_rows(run_dir, name):
    path = Path(run_dir) / f"{name}.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
