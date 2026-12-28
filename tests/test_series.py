"""Counting, series through a fake lock, tables and export."""
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memlab import checks, export, limits, report, runner, series
from memlab.__main__ import main
from memlab.runlog import read_json, read_rows

# Logs what it was given; while fail_first exists it answers "not ready" (or a harness error without running).
FAKE_LOCK = """import os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
flag = os.path.join(here, "not_ready")
if os.path.exists(flag):
    os.remove(flag)
    sys.exit(75)
sys.exit(subprocess.call(sys.argv[1:]))
"""


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir)
        self.lab = self.dir / "lab"
        self.lock = self.dir / "one_run.py"
        self.lock.write_text(FAKE_LOCK)
        patch = mock.patch.dict(os.environ, {"MEMLAB_LAB": str(self.lab), "MEMLAB_RUN_LOCK": str(self.lock)})
        patch.start()
        self.addCleanup(patch.stop)
        self.said = []

    def series(self, name="s", systems=("md-folder", "md-file"), tests=("2a",), seeds=(1, 2), **kw):
        return series.run_series(name, list(systems), list(tests), list(seeds), pause=0.01, say=self.said.append,
                                 **{"trial": True, **kw})

    def calls(self):
        return (self.dir / "calls").read_text().splitlines()


class Counting(unittest.TestCase):
    def test_distinct_facts_not_rows(self):
        rows = [{"what": "confirmed fact lost", "token": t, "view": v} for t in "ab" for v in ("listing", "bytes")]
        rows += [{"what": "not findable", "token": "c"}, {"what": "store did not open"}]
        self.assertEqual(checks.distinct(rows),
                         {"confirmed fact lost": 2, "not findable": 1, "store did not open": 0})
        self.assertEqual(runner.words({"violations": rows, "confirmed_facts": 9}),
                         "confirmed fact lost 2 of 9 facts; not findable 1 of 9 facts; store did not open")


def fake_run(lab, n, test, seed, control, word, lost=0, observations=(), **facts):
    folder = lab / "runs" / f"run-{n}"
    folder.mkdir(parents=True)
    run = {"system": "x", "version": "1", "test": test, "seed": seed, "control": control,
           "settings": {"seed": seed}, "started": n}
    violations = [{"what": "confirmed fact lost", "token": str(i), "view": v}
                  for i in range(lost) for v in ("listing", "bytes")]
    (folder / "run.json").write_text(json.dumps(run))
    (folder / "verdict.json").write_text(json.dumps(
        {"verdict": word, "violations": violations, "observations": list(observations), **facts}))


class Table(Temp):
    def test_cells_and_observations(self):
        kept = {"what": "bytes left after a delete", "token": "t", "files": ["data/0123456789abcdef.md"]}
        for n, (seed, word, lost) in enumerate([(1, "failed", 4), (2, "held", 0), (3, "failed", 8)]):
            fake_run(self.lab, n, "1a", seed, False, word, lost, confirmed_facts=19 + seed % 2,
                     save_median_s=0.001 * seed, empty_files=0)
        fake_run(self.lab, 10, "4", 1, True, "no control")
        fake_run(self.lab, 11, "4", 1, False, "no control", observations=[kept])
        fake_run(self.lab, 12, "4", 2, False, "harness error")
        fake_run(self.lab, 13, "4", 2, False, "held")
        fake_run(self.lab, 14, "1b", 1, False, "held", empty_files=3, observations=[
            {"what": "interrupted save", "state": state} for state in ("absent", "absent", "complete")])
        text = report.table(self.lab)
        self.assertIn("failed 2/3, held 1/3, lost 0-8 of 19-20", text)
        self.assertIn("no control 1/2, held 1/2, control: no control 1/1, harness errors repeated: 1", text)
        self.assertIn("save median 1.00-3.00 ms", text)
        self.assertIn("deleted text left in *.md (0-1 facts)", text)
        self.assertIn("interrupted absent/complete/partial 2/1/0; empty files 3", text)


class Series(Temp):
    def test_order_resume_table_and_export(self):
        (self.dir / "not_ready").touch()
        self.assertEqual(self.series(), 0, self.said)
        order = [(c.split("--seed ")[1].split()[0], c.split("--system ")[1].split()[0], c.endswith("--control"))
                 for c in self.calls()]
        expected = [(seed, s, control) for seed in "12" for s in ("md-folder", "md-file")
                    for control in (True, False)]
        self.assertEqual(order, [expected[0], *expected], "the run that was not ready is tried again")
        self.assertTrue(all("--no-wait" in c for c in self.calls()))
        listed = series.rows("s", self.lab)
        self.assertEqual(len(listed), 8)
        for row in listed:  # md-file's race is a matter of timing: what it lost is not asserted here
            self.assertIn(row["verdict"], ("held", "failed"))
            self.assertEqual(row["confirmed_facts"], 40)
            self.assertGreater(row["seconds"], 0)
            stored = read_json(self.lab / "runs" / row["run"] / "verdict.json")
            self.assertEqual(stored["distinct"], row["distinct"])

        self.assertEqual(self.series(), 0)
        self.assertEqual(len(self.calls()), 9, "finished pairs are skipped")
        self.assertEqual(len(series.rows("s", self.lab)), 8)

        text = report.table(series_name="s")
        self.assertIn("held 2/2", text)
        self.assertRegex(text, r"overlap \S+ of 40 writes")
        self.assertNotIn("control:", text)

        who = ({str(Path.home())}, {"Secret-Box"}, {"zzsecretuser"})
        run = self.lab / "runs" / listed[0]["run"]
        with open(run / "ops.jsonl", "a") as f:
            f.write(json.dumps({"error": f"{Path.home()}/x on SECRET-box", "pad": "p" * 70000}) + "\n")
        self.assertEqual(export.export("s", self.dir / "out", who=who), 8)
        with gzip.open(self.dir / "out" / run.name / "ops.jsonl.gz", "rt") as f:
            last = json.loads(f.read().splitlines()[-1])
        self.assertEqual(last["error"], "~/x on <host>")
        self.assertTrue((self.dir / "out" / run.name / "views.jsonl").exists())

        for leak in ("by zzsecretuser", "/Users/somebody/x"):
            with open(run / "actors.jsonl", "a") as f:
                f.write(json.dumps({"event": "x", "error": leak}) + "\n")
            with self.assertRaisesRegex(export.ExportError, "nothing written"):
                export.export("s", self.dir / "out2", who=who)
            self.assertFalse((self.dir / "out2").exists())
            (run / "actors.jsonl").write_text("")

    def test_a_harness_error_is_repeated_once_and_both_are_kept(self):
        real = series._execute

        def broken(*args):
            folder = real(*args)
            result = read_json(folder / "verdict.json")
            (folder / "verdict.json").write_text(json.dumps({**result, "verdict": "harness error"}))
            return folder

        with mock.patch.object(series, "_execute", broken):
            self.assertEqual(self.series(systems=["md-folder"], seeds=[1]), 2)
        self.assertEqual([r["attempt"] for r in series.rows("s", self.lab)], [1, 2, 1, 2])
        self.assertEqual(self.series(systems=["md-folder"], seeds=[1]), 2)
        self.assertEqual(len(self.calls()), 4, "not repeated a third time")

    def test_refusals(self):
        with mock.patch.object(runner, "harness_commit", return_value="abc+dirty"):
            with self.assertRaisesRegex(series.SeriesError, "uncommitted"):
                self.series(trial=False)
        self.lock.unlink()
        with self.assertRaisesRegex(series.SeriesError, "no run lock script"):
            self.series()
        self.assertFalse((self.lab / "runs").exists())

    def test_no_wait_exits_75_at_once(self):
        busy = {"free_memory_percent": 50, "free_disk_bytes": 10**12, "load": 99.0}
        with mock.patch.object(limits.wait_for_machine, "__defaults__", (lambda path: busy, 600, 15.0)):
            code = main(["run", "--system", "md-folder", "--test", "1a", "--seed", "1", "--no-wait"])
        self.assertEqual(code, 75)
        self.assertEqual(list((self.lab / "runs").iterdir()), [])

    def test_empty_files_are_recorded(self):
        from memlab.scan import empty_files
        (self.dir / "e").touch()
        self.assertIn(str(self.dir / "e"), empty_files([self.dir]))
        folder, result = runner.run_one("md-folder", "1a", True, 1, facts=2, lab=self.lab, preflight=False)
        self.assertEqual(result["empty_files"], 0)
        self.assertTrue([a for a in read_rows(folder, "actors") if a["event"] == "empty_files"])


class Plan(Temp):
    def test_seeds_and_settings_per_test(self):
        file = self.dir / "plan.json"
        file.write_text(json.dumps({"1a": {"seeds": [101, 102], "facts": 3}, "4": {"seeds": [101], "facts": 2}}))
        code = series.run_series("p", ["md-folder", "md-file"], (), (), trial=True, plan=series.read_plan(file),
                                 say=self.said.append)
        self.assertEqual(code, 0, self.said)
        listed = series.rows("p", self.lab)
        order = [(r["seed"], r["test"], r["system"], r["control"]) for r in listed]
        self.assertEqual(order, [(seed, test, s, control) for seed, test in ((101, "1a"), (101, "4"), (102, "1a"))
                                 for s in ("md-folder", "md-file") for control in (True, False)])
        self.assertEqual({r["confirmed_facts"] for r in listed if r["test"] == "4"}, {2})
        self.assertEqual(len(self.said), 12, "one line per run")

    def test_the_counted_plan_matches_the_rules(self):
        plan = series.read_plan(runner.REPO / "docs" / "plan.json")
        self.assertEqual({t: (s[0], s[-1], len(s)) for t, (s, _) in plan.items()},
                         {"1a": (101, 110, 10), "1b": (101, 105, 5), "2a": (101, 105, 5), "2b": (101, 105, 5),
                          "3": (101, 103, 3), "4": (101, 103, 3)})
        (self.dir / "bad.json").write_text('{"1a": {"seeds": [1], "rounds": 2}}')
        with self.assertRaises(series.SeriesError):
            series.read_plan(self.dir / "bad.json")
