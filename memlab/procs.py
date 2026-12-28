"""Processes of one run: own process group, clean environment, kill and verify dead."""
import os
import signal
import subprocess
import time

PROXY = "http://127.0.0.1:9"


def clean_env(home, extra=None):
    """Environment built from nothing: no real key can leak in, nothing gets out."""
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(home),
        "TMPDIR": str(home / "tmp"),
        "LANG": "en_US.UTF-8",
        "DO_NOT_TRACK": "1",
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
    }
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env[name] = env[name.lower()] = PROXY
    env.update(extra or {})
    return env


def group_alive(pgid):
    """True while the group has a member that is not a zombie."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # macOS answers EPERM for a group of zombies
    out = subprocess.run(["/bin/ps", "-A", "-o", "pgid=,stat="], capture_output=True, text=True, check=True).stdout
    return any(line.split()[0] == str(pgid) and not line.split()[1].startswith("Z")
               for line in out.splitlines() if line.strip())


class Procs:
    """Only process groups started (or adopted) here are ever signalled."""

    def __init__(self):
        self._groups = {}  # pgid -> Popen or None, while it may be alive
        self._owned = set()

    def start(self, argv, env, cwd, stderr_path):
        with open(stderr_path, "ab") as err:
            proc = subprocess.Popen([str(a) for a in argv], env=env, cwd=cwd, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=err, start_new_session=True, bufsize=0)
        self._groups[proc.pid] = proc
        self._owned.add(proc.pid)
        return proc

    def adopt(self, proc):
        """A process an adapter started itself (with start_new_session=True), e.g. a database."""
        self._groups[proc.pid] = proc
        self._owned.add(proc.pid)

    def signal_kill(self, pgid):
        """Send SIGKILL to one of our groups; returns the monotonic time of the signal."""
        if pgid not in self._owned:
            raise ValueError(f"process group {pgid} was not started by this run")
        sent = time.monotonic()
        if pgid not in self._groups:
            return sent  # already verified dead: the number may belong to someone else now
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        return sent

    def verify_dead(self, pgid, timeout=10.0):
        if pgid not in self._groups:
            return
        proc = self._groups[pgid]
        deadline = time.monotonic() + timeout
        if proc is not None:
            proc.wait(timeout)
        while group_alive(pgid):
            if time.monotonic() > deadline:
                raise RuntimeError(f"process group {pgid} is still alive after SIGKILL")
            time.sleep(0.01)
        self._groups.pop(pgid, None)

    def kill(self, pgid):
        sent = self.signal_kill(pgid)
        self.verify_dead(pgid)
        return sent

    def alive(self):
        return [pgid for pgid in self._groups if group_alive(pgid)]

    def forget_dead(self):
        for pgid, proc in list(self._groups.items()):
            if (proc is None or proc.poll() is not None) and not group_alive(pgid):
                del self._groups[pgid]

    def kill_all(self):
        """Returns the groups that had to be killed."""
        leftovers = self.alive()
        for pgid in list(self._groups):
            self.kill(pgid)
        return leftovers
