"""Three baselines, each a host process of memlab/hosts/baseline.py. Not products: they show what the tests
say about the plainest ways to keep a memory. None of them calls fsync itself, renames or takes a lock."""
import platform
import sqlite3
import sys
from pathlib import Path

from ..adapter import StdioClient, System
from . import register

HOST = Path(__file__).resolve().parent.parent / "hosts" / "baseline.py"


class Baseline(System):
    def version(self):  # the host runs under this same interpreter
        return f"python {platform.python_version()}, sqlite {sqlite3.sqlite_version}"

    def open_client(self, label):
        argv = [sys.executable, "-I", HOST, self.name, self.data]
        return StdioClient(self.procs, argv, self.env, self.run_dir, self.stderr_path(label))


@register
class MdFolder(Baseline):
    """One Markdown file per fact, plain open/write/close. Search: the words of the question over all files,
    ranked by the number of different words matched. listing: files with the token. delete: the file is
    removed. change: the same file is written again."""

    name = promise_key = "md-folder"


@register
class MdFile(Baseline):
    """One MEMORY.md; a save reads the whole file, appends a line and writes the whole file back, as an
    agent's edit tool does. No lock. Search as md-folder, over lines. delete: the line is removed.
    change: the line is replaced."""

    name = promise_key = "md-file"

    def truth_paths(self):
        return [self.data / "MEMORY.md"]


@register
class SqliteFts5(Baseline):
    """Python's sqlite3, one FTS5 table, default journal and synchronous settings, commit before the answer,
    default 5 s busy timeout. Search: BM25, the words joined with OR. listing: rows with the token.
    delete: DELETE. change: UPDATE."""

    name = promise_key = "sqlite-fts5"
