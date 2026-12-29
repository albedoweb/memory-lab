#!/usr/bin/env python3
"""Is a copy of a folder one moment? A writer appends the same counter to two files far apart in a folder of
thousands of files, first to one, then to the other. In a copy of one moment the first file is equal to the second
or one record ahead (the write in flight). Arms: clonefile() on the folder; `cp -c -R` (clone file by file) and
`cp -R` as controls that the probe can see a copy which is not one moment."""
import argparse
import ctypes
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "lab" / "backup-ind" / "probe"
OUT = ROOT / "docs" / "checks" / "backup" / "independent.jsonl"
REC = struct.Struct("<Q")


def writer(first, second, stop, pause_us, limit_s):
    a = os.open(first, os.O_WRONLY | os.O_APPEND)
    b = os.open(second, os.O_WRONLY | os.O_APPEND)
    n, end = 0, time.monotonic() + limit_s
    while time.monotonic() < end and (n & 255 or not os.path.exists(stop)):
        n += 1
        os.write(a, REC.pack(n))
        os.write(b, REC.pack(n))
        until = time.perf_counter() + pause_us / 1e6
        while time.perf_counter() < until:
            pass


def last(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        whole = size - size % REC.size
        if not whole:
            return 0
        f.seek(whole - REC.size)
        return REC.unpack(f.read(REC.size))[0]


def copy(arm, src, dst):
    if arm == "clonefile":
        lib = ctypes.CDLL(None, use_errno=True)
        if lib.clonefile(os.fsencode(src), os.fsencode(dst), 0):
            raise OSError(ctypes.get_errno(), "clonefile")
    else:
        subprocess.run(["/bin/cp", *(["-c"] if arm == "cp -c -R" else []), "-R", str(src), str(dst)],
                       check=True, timeout=300)


def main():
    if sys.argv[1] == "writer":
        return writer(sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5]), float(sys.argv[6]))
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["run"])
    ap.add_argument("--dirs", type=int, default=50)
    ap.add_argument("--files", type=int, default=100)
    ap.add_argument("--copies", type=int, default=50)
    a = ap.parse_args()
    for arm in ("clonefile", "cp -c -R", "cp -R"):
        for order in ("low-high", "high-low"):
            shutil.rmtree(WORK, ignore_errors=True)
            src = WORK / "src"
            for d in range(a.dirs):
                (src / f"d{d:03d}").mkdir(parents=True)
                for f in range(a.files):
                    (src / f"d{d:03d}" / f"f{f:03d}").write_bytes(b"x" * 1024)
            low, high = "d000/f000", f"d{a.dirs - 1:03d}/f{a.files - 1:03d}"
            for name in (low, high):
                (src / name).write_bytes(b"")
            first, second = (low, high) if order == "low-high" else (high, low)
            count = a.copies if arm == "clonefile" else 10
            stop = WORK / "stop"
            p = subprocess.Popen([sys.executable, __file__, "writer", str(src / first), str(src / second), str(stop),
                                  "100", "600"])
            gaps, during, took = [], [], []
            try:
                while last(src / second) < 100:
                    time.sleep(0.01)
                for i in range(count):
                    if os.path.getsize(src / first) > 40_000_000 or p.poll() is not None:
                        raise SystemExit("writer stopped or file over limit")
                    dst = WORK / "copy"
                    before, t = last(src / second), time.monotonic()
                    copy(arm, src, dst)
                    took.append(time.monotonic() - t)
                    during.append(last(src / second) - before)
                    gaps.append(last(dst / first) - last(dst / second))
                    shutil.rmtree(dst)
            finally:
                stop.write_text("")
                p.wait(30)
            took.sort()
            during.sort()
            row = {"system": "none", "batch": "probe-one-moment", "arm": arm, "writer_order": order,
                   "files": a.dirs * a.files, "copies": len(gaps),
                   "one_moment": sum(g in (0, 1) for g in gaps), "not_one_moment": sum(g not in (0, 1) for g in gaps),
                   "gap_min": min(gaps), "gap_max": max(gaps), "writes_during_copy_median": during[len(during) // 2],
                   "writes_during_copy_min": during[0], "copy_s_median": round(took[len(took) // 2], 3),
                   "copy_s_max": round(took[-1], 3)}
            with open(OUT, "a") as f:
                f.write(json.dumps(row) + "\n")
            print(json.dumps(row), flush=True)
    shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    main()
