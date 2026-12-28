"""Copies the records of a series for publication, without home paths, host names or user names."""
import getpass
import gzip
import json
import platform
import re
import socket
import subprocess
from pathlib import Path

from . import runner, series

FILES = ["run.json", "verdict.json", "actors.jsonl", "confirmed.jsonl", "ops.jsonl", "views.jsonl"]
GZIP_OVER = 64 * 1024
_ANY_HOME = re.compile(r"/(?:Users|home)/[^/\s\"'<>]+")


class ExportError(Exception):
    pass


def identity():
    """(home paths, host names, user names) of this machine."""
    hosts = {socket.gethostname(), platform.node()}
    for key in ("ComputerName", "LocalHostName", "HostName"):
        try:
            hosts.add(subprocess.run(["/usr/sbin/scutil", "--get", key], capture_output=True,
                                     text=True).stdout.strip())
        except OSError:
            pass  # not macOS
    hosts |= {h.split(".")[0] for h in hosts}
    homes = {str(Path.home()), str(Path.home().resolve())}
    return homes, {h for h in hosts if len(h) >= 3 and h != "localhost"}, {getpass.getuser()}


def _clean(value, replacements):
    if isinstance(value, str):
        for pattern, new in replacements:
            value = pattern.sub(new, value)
        return value
    if isinstance(value, list):
        return [_clean(v, replacements) for v in value]
    if isinstance(value, dict):
        return {_clean(k, replacements): _clean(v, replacements) for k, v in value.items()}
    return value


def _convert(text, lines, replacements):
    """Replacing inside the parsed values: a name escaped in JSON is still found."""
    def dump(part, **kw):
        return json.dumps(_clean(json.loads(part), replacements), ensure_ascii=False, **kw)

    if lines:
        return "".join(dump(part) + "\n" for part in text.split("\n") if part)
    return dump(text, indent=1) + "\n"


def export(name, out, lab=None, who=None):
    """Returns the number of runs. Nothing is written if any name is left anywhere."""
    homes, hosts, users = who or identity()
    replacements = [(re.compile(re.escape(h)), "~") for h in sorted(homes, key=len, reverse=True)]
    replacements += [(re.compile(re.escape(h), re.IGNORECASE), "<host>")
                     for h in sorted(hosts, key=len, reverse=True)]
    lab = (Path(lab) if lab else runner.lab_dir()).resolve()
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise ExportError(f"{out} is not empty")
    try:
        listed = series.rows(name, lab)
        texts = {"series.jsonl": _convert(series.path(name, lab).read_text(encoding="utf-8"), True, replacements)}
    except series.SeriesError as e:
        raise ExportError(str(e)) from None
    for row in listed:
        folder = lab / "runs" / row["run"]
        if not (folder / "run.json").is_file():
            raise ExportError(f"run folder is missing: {row['run']}")
        for file in FILES:
            if (folder / file).is_file():
                texts[f"{row['run']}/{file}"] = _convert((folder / file).read_text(encoding="utf-8"),
                                                        file.endswith(".jsonl"), replacements)
    forbidden = [w.lower() for w in (*homes, *hosts, *users) if w]
    left = [file for file, text in texts.items()
            if _ANY_HOME.search(text + file) or any(w in (text + file).lower() for w in forbidden)]
    if left:
        raise ExportError(f"a home path, host name or user name is left, nothing written: {', '.join(left[:5])}")
    for file, text in texts.items():
        target = out / file
        target.parent.mkdir(parents=True, exist_ok=True)
        data = text.encode()
        if len(data) > GZIP_OVER:
            target.with_name(target.name + ".gz").write_bytes(gzip.compress(data, mtime=0))
        else:
            target.write_bytes(data)
    return len({row["run"] for row in listed})
