"""Launcher of the Hindsight API server: hindsight_host.py RUN_DIR.

Run by the Python of the Hindsight install with -I, so it imports nothing from memlab. It proves that every path the
server and its embedded PostgreSQL will use is inside the run folder, records socket connects, then calls the
server's own command-line entry point. Configuration and the reasons for it: docs/adapters/hindsight.md.
"""
import os
import signal
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs


def inside(run, name, path):
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(run):
        raise SystemExit(f"refusing to start: {name} {resolved} is outside the run folder {run}")
    print(f"path {name}: {resolved}", file=sys.stderr, flush=True)


def stop_with_parent():
    """The tester holds our stdin. If it dies, stop as on SIGTERM, so no server or database is left behind."""
    while os.read(0, 4096):
        pass
    os.kill(os.getpid(), signal.SIGTERM)


def main(run_dir):
    os.dup2(2, 1)  # nobody reads our stdout: a full pipe would block the server
    run = Path(run_dir).resolve()

    def connections(event, args):  # connects made through Python sockets that leave this machine
        if event == "socket.connect":
            address = args[1]
            if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
                with open(run / "network.log", "a", encoding="utf-8") as f:
                    f.write(f"{os.getpid()} {address!r}\n")

    sys.addaudithook(connections)

    inside(run, "cwd", os.getcwd())
    inside(run, "HOME", os.environ["HOME"])
    inside(run, "home of the user as Python sees it", Path.home())
    inside(run, "TMPDIR", os.environ["TMPDIR"])
    inside(run, "pg0 folder (binaries, instance files)", Path.home() / ".pg0")
    inside(run, "~/.hindsight", Path.home() / ".hindsight")
    url = os.environ["HINDSIGHT_API_DATABASE_URL"]
    if not url.startswith("pg0://"):
        raise SystemExit("refusing to start: the database is not the embedded one")
    query = parse_qs(url.partition("?")[2], keep_blank_values=True)
    inside(run, "PostgreSQL data", query["data_dir"][0])
    for name in ("PG0_EXECUTABLE", "PGDATA", "PGHOST"):
        if name in os.environ:
            raise SystemExit(f"refusing to start: {name} is set")

    from dotenv import find_dotenv

    inside(run, ".env the server will load", find_dotenv(usecwd=True))

    threading.Thread(target=stop_with_parent, daemon=True).start()
    sys.argv = ["hindsight-api"]
    from hindsight_api.main import main as server

    server()


if __name__ == "__main__":
    main(*sys.argv[1:])
