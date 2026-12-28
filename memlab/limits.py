"""All limits in one place."""
import os
import shutil
import subprocess
import time

MAX_CLIENTS = 4
MAX_FACTS = 10_000
MAX_DATA_BYTES = 500 * 1000 * 1000
MAX_RUN_SECONDS = 15 * 60
# Test 7 alone (size): a run that would pass one of these is not made (`not run` and the projection).
SIZE_MAX_SECONDS = 10 * 60
SIZE_MAX_DATA_BYTES = 2 * 1000 * 1000 * 1000

MIN_FREE_MEMORY_PERCENT = 20
MIN_FREE_DISK_BYTES = float(os.environ.get("MEMLAB_MIN_DISK_GB") or 85) * 2**30  # as `df -g` counts, like the run lock
MAX_LOAD = 10.0
MAX_WAIT_SECONDS = 10 * 60


class LimitExceeded(Exception):
    """A run over a limit is stopped and marked as a harness error."""


class NotReady(LimitExceeded):
    """The machine is not fit for a run now; nothing was started."""


def machine(path):
    free = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_level"],
                          capture_output=True, text=True, check=True).stdout
    return {"free_memory_percent": int(free), "free_disk_bytes": shutil.disk_usage(path).free,
            "load": os.getloadavg()[0]}


def problems(state):
    found = []
    if state["free_memory_percent"] < MIN_FREE_MEMORY_PERCENT:
        found.append(f"free memory {state['free_memory_percent']}% < {MIN_FREE_MEMORY_PERCENT}%")
    if state["free_disk_bytes"] < MIN_FREE_DISK_BYTES:
        found.append(f"free disk {state['free_disk_bytes'] / 2**30:.0f} GB < {MIN_FREE_DISK_BYTES / 2**30:.0f} GB")
    if state["load"] > MAX_LOAD:
        found.append(f"load {state['load']:.1f} > {MAX_LOAD:.0f}")
    return found


def wait_for_machine(path, probe=machine, wait=MAX_WAIT_SECONDS, pause=15.0):
    """Plain sleep until the machine is fit for a run; give up with a clear message."""
    deadline = time.monotonic() + wait
    while True:
        state = probe(path)
        bad = problems(state)
        if not bad:
            return state
        if time.monotonic() >= deadline:
            raise NotReady(f"machine not ready after {wait:.0f} s: {'; '.join(bad)}")
        time.sleep(pause)
