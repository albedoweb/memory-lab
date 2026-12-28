"""Raw byte scan of a data folder for tokens (UTF-8 and UTF-16LE)."""
import os
import re
from pathlib import Path

from .facts import Fact

TOKEN_LENGTH = 10
CHUNK = 1 << 20
_ASCII = re.compile(rb"[a-z]{%d,}" % TOKEN_LENGTH)
_UTF16 = re.compile(rb"(?:[a-z]\x00){%d,}" % TOKEN_LENGTH)
_OVERLAP = 2 * TOKEN_LENGTH - 1  # the longest encoded token minus one byte


def _files(paths):
    for root in paths:
        root = Path(root)
        if root.is_file():
            yield root
            continue
        for folder, _, names in os.walk(root):
            for name in names:
                path = Path(folder) / name
                if path.is_file() and not path.is_symlink():
                    yield path


def size_bytes(paths):
    total = 0
    for path in _files(paths):
        try:
            total += path.stat().st_size
        except FileNotFoundError:
            pass  # a temporary file of the running system
    return total


def empty_files(paths):
    return sorted(str(p) for p in _files(paths) if p.stat().st_size == 0)


def _windows(run, wanted):
    for i in range(len(run) - TOKEN_LENGTH + 1):
        piece = run[i:i + TOKEN_LENGTH]
        if piece in wanted:
            yield piece


def scan(paths, tokens, chunk=CHUNK):
    """token -> sorted list of files (paths as given) that contain it."""
    wanted = {t.encode(): t for t in tokens}
    assert all(len(t) == TOKEN_LENGTH for t in wanted), "tokens have a fixed length"
    found = {t: set() for t in tokens}
    for path in _files(paths):
        tail = b""
        try:
            with open(path, "rb") as f:
                while True:
                    block = f.read(chunk)
                    if not block:
                        break
                    data = tail + block
                    for match in _ASCII.finditer(data):
                        for piece in _windows(match.group(), wanted):
                            found[wanted[piece]].add(str(path))
                    for match in _UTF16.finditer(data):
                        for piece in _windows(match.group()[::2], wanted):
                            found[wanted[piece]].add(str(path))
                    tail = data[-_OVERLAP:]
        except FileNotFoundError:
            continue  # removed by the running system between listing and reading
    return {t: sorted(files) for t, files in found.items()}
