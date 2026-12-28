#!/usr/bin/env python3
"""Runs one command at a time: `python3 one_run.py COMMAND ARGS...` waits for the lock file beside it, then runs the command.
The series scripts take it as MEMLAB_RUN_LOCK. The system frees the lock when this process ends, also after a crash."""
import fcntl
import json
import os
import subprocess
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) < 2:
    sys.exit(__doc__)
lab = os.environ.get("MEMLAB_LAB") or os.path.join(here, "lab")
os.makedirs(lab, exist_ok=True)
with open(os.path.join(lab, "one_run.lock"), "a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    start = time.time()
    code = subprocess.call(sys.argv[1:])
    with open(os.path.join(here, "runs.jsonl"), "a") as log:  # scripts/scripted_rows.py reads it
        log.write(json.dumps({"start": start, "end": time.time(), "code": code, "command": sys.argv[1:]}) + "\n")
sys.exit(code if code >= 0 else 128 - code)
