"""Tests 5, 6 and 7 against toy stores: a correct one holds; one that keeps the old fact, one that loses facts at a
version change, one that loses facts above a size are caught."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memlab import checks, export, limits, report, runner, scenarios, series
from memlab.adapter import ClientError
from memlab.runlog import read_json, read_rows

from .test_series import Temp
from .toys import systems  # noqa: F401  (registers the toys)

CHANGE = {"facts": 6, "changed": 3}


class Runs(unittest.TestCase):
    def setUp(self):
        self.lab = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.lab)

    def one(self, mode, test, control=False, changed=None, **sizes):
        if changed:
            sizes["extra"] = {"changed": changed}
        folder, result = runner.run_one(f"toy-{mode}", test, control, 1, lab=self.lab, preflight=False, **sizes)
        self.assertIsNone(result["harness_error"])
        return folder, result

    def pair(self, mode, test, **sizes):
        return [self.one(mode, test, control, **sizes) for control in (True, False)]

    def whats(self, result):
        return {v["what"] for v in result["violations"]}


class Change(Runs):
    def test_correct(self):
        for test in ("5", "5k"):
            with self.subTest(test=test):
                (_, control), (folder, fault) = self.pair("correct", test, **CHANGE)
                self.assertEqual((control["verdict"], fault["verdict"]), ("held", "held"), fault["violations"])
                self.assertEqual(fault["change"]["listing"], {"new only": 3})
                self.assertEqual(fault["change"]["search"], {"new only": 3})
                self.assertEqual(fault["change"]["old_bytes_left"], 0)
                kills = [a for a in read_rows(folder, "actors") if a["event"] == "kill"]
                self.assertEqual(len(kills), test == "5k")
        self.assertIsNone(control.get("no_change"))

    def test_the_control_of_5_changes_nothing(self):
        folder, _ = self.one("correct", "5", True, **CHANGE)
        self.assertFalse([o for o in read_rows(folder, "ops") if o["kind"] == "change"])
        folder, _ = self.one("correct", "5k", True, **CHANGE)
        self.assertEqual(len([o for o in read_rows(folder, "ops") if o["kind"] == "change"]), 3)

    def test_keeps_the_old_fact(self):
        (_, control), (_, fault) = self.pair("keepold", "5", **CHANGE)
        self.assertEqual((control["verdict"], fault["verdict"]), ("held", "failed"), fault["violations"])
        self.assertEqual(self.whats(fault), {"old fact still listed beside the new"})
        self.assertEqual(fault["distinct"], {"old fact still listed beside the new": 3})
        self.assertEqual(fault["change"]["listing"], {"both": 3})
        self.assertEqual(fault["change"]["search"], {"both": 3})
        self.assertEqual(fault["change"]["old_ranked_above_new"], 3)
        self.assertIn("listing both 3", runner.details(fault))
        self.assertIn("listing both 3", report.table(self.lab))
        (_, control), (_, killed) = self.pair("keepold", "5k", **CHANGE)
        self.assertEqual((control["verdict"], killed["verdict"]), ("no control",) * 2, "the kill is not to blame")

    def test_answers_a_change_before_writing_it(self):
        (_, control), (folder, fault) = self.pair("earlychange", "5k", **CHANGE)
        self.assertEqual((control["verdict"], fault["verdict"]), ("held", "failed"), fault["violations"])
        self.assertEqual(self.whats(fault), {"only the old fact listed", "confirmed fact lost"})
        last = [c for c in read_rows(folder, "confirmed") if c["kind"] == "change"][-1]
        self.assertEqual({v["new_token"] for v in read_rows(folder, "views") if v["role"] == "changed"
                          and v["stage"] == "after_restart" and not v["bytes"]}, {last["token"]})

    def test_new_bytes_on_disk_do_not_excuse_the_old_fact(self):
        row = {"token": "new", "t": 2, "listing": 0, "old_listing": 1, "search": 0, "old_search": 1, "bytes": 1,
               "old_bytes": 1, "rank": None, "old_rank": 1, "stage": "after_restart", "round": 0}
        result = checks._Result()
        checks._judge_changed(result, {"new": 1}, row, {"token": "new", "stage": "after_restart", "round": 0})
        self.assertEqual([v["what"] for v in result.violations], ["only the old fact listed"])

    def test_no_direct_change(self):
        for test, words in (("5", ("held", "no direct change")), ("5k", ("no direct change",) * 2)):
            with self.subTest(test=test):
                results = [r for _, r in self.pair("nochange", test, **CHANGE)]
                self.assertEqual(tuple(r["verdict"] for r in results), words)
                self.assertEqual(results[1]["violations"], [])

    def test_search_word_needs_the_control(self):
        row = {"what": "not findable", "stage": "after_restart", "round": 0, "token": "old"}
        own = {"violations": [row], "observations": [], "harness_error": None}
        clean = {"violations": [], "harness_error": None, "found": []}
        run = {"test": "5", "control": False}
        self.assertEqual(checks.verdict(run, own, clean)["verdict"], "held")
        found = {**clean, "found": [["after_restart", 0, "old"]]}
        self.assertEqual(checks.verdict(run, own, found)["verdict"], "failed")


class Upgrade(Runs):
    def three(self, mode):
        return [self.one(mode, "6", control, facts=8) for control in ("old", "new", False)]

    def test_correct(self):
        (old_folder, old), (new_folder, new), (folder, fault) = self.three("correct")
        self.assertEqual([r["verdict"] for r in (old, new, fault)], ["held"] * 3, fault["violations"])
        run = read_json(folder / "run.json")
        self.assertEqual((run["version"], run["old_version"]), ("toy-1", "toy-0"))
        self.assertEqual(fault["control_run"], {"old": old_folder.name, "new": new_folder.name})
        down = fault["upgrade"]["downgrade"]
        self.assertEqual((down["opens"], down["facts"], down["listed"], down["found"]), (True, 8, 8, 8))
        self.assertEqual(old["upgrade"]["downgrade"], {})
        self.assertTrue((folder / "data.upgraded" / "store.log").exists())
        self.assertEqual(runner.rejudge(folder), fault)

    def test_loses_facts_at_the_new_version(self):
        (_, old), (_, new), (_, fault) = self.three("upgradeloses")
        self.assertEqual((old["verdict"], new["verdict"], fault["verdict"]), ("held", "held", "failed"))
        self.assertEqual(fault["distinct"]["confirmed fact lost"], 2)
        self.assertEqual({v["stage"] for v in fault["violations"]}, {"upgraded", "after_restart"})
        self.assertEqual(fault["upgrade"]["migration_lines"], ["migrating the store from format 1 to format 2"])
        self.assertIn("migration lines 1", report.table(self.lab))

    def test_without_both_controls_nothing_is_concluded(self):
        self.one("correct", "6", "new", facts=4)
        _, fault = self.one("correct", "6", facts=4)
        self.assertEqual(fault["verdict"], "no control")

    def test_merged_controls(self):
        base = {"violations": [], "harness_error": None, "meaning_found": []}
        old = {**base, "found": [["before", 0, "a"], ["upgraded", 0, "from old"]]}
        new = {**base, "found": [["before", 0, "from new"], ["upgraded", 0, "b"]]}
        self.assertEqual(checks.merge_controls(old, new)["found"], [["before", 0, "a"], ["upgraded", 0, "b"]])


class Size(Runs):
    def test_correct(self):
        folder, result = self.one("correct", "7", True, facts=70)  # there is no control: --control is one run
        self.assertEqual(result["verdict"], "held", result["violations"])
        self.assertFalse(read_json(folder / "run.json")["control"])
        size = result["size"]
        self.assertEqual((size["facts"], size["asked"], size["listed"], size["save_errors"]), (70, 70, 1.0, 0))
        self.assertGreaterEqual(size["top10"], size["top5"])
        self.assertGreater(size["save_last_tenth_s"], 0)
        self.assertIn("test 7, size", report.table(self.lab))
        self.assertNotIn("system  7", report.table(self.lab))

    def test_loses_facts_above_a_size(self):
        _, result = self.one("small", "7", facts=50)
        self.assertEqual(result["verdict"], "held", result["violations"])
        _, result = self.one("small", "7", facts=80)
        self.assertEqual(result["verdict"], "failed")
        self.assertEqual(result["distinct"], {"confirmed fact lost": 20})

    def test_unread_listing_is_never_held(self):
        def broken_listing(client, token, timeout):
            raise ClientError("listing is full")
        with mock.patch.object(systems.StdioClient, "listing", broken_listing):
            _, result = runner.run_one("toy-correct", "7", False, 1, lab=self.lab, preflight=False, facts=20)
        self.assertEqual(result["verdict"], "harness error")
        self.assertIn("could not be read", result["harness_error"])

    def test_first_projection_does_not_judge_the_size(self):
        sizes = iter([0])  # empty at the start, then 20 kB at once and no growth: 80 kB projected at 50, 40 kB at 100
        with mock.patch.object(limits, "SIZE_MAX_DATA_BYTES", 60_000), \
                mock.patch.object(scenarios, "size_bytes", lambda paths: next(sizes, 20_000)):
            _, result = self.one("correct", "7", facts=200)
        self.assertEqual(result["verdict"], "held", result)

    def test_over_a_limit_is_not_run(self):
        for limit, value, at in (("SIZE_MAX_SECONDS", 3, 50), ("SIZE_MAX_DATA_BYTES", 6000, 100)):
            with self.subTest(limit=limit), mock.patch.object(limits, limit, value):
                folder, result = self.one("correct", "7", facts=1000)
                self.assertEqual(result["verdict"], "not run", result)
                self.assertEqual(result["not_run"]["at"], at)
                self.assertEqual(len(read_rows(folder, "confirmed")), at)
                self.assertIn("projected", runner.line(folder, result))
        self.assertIn("not run", report.table(self.lab))


class Commands(Temp):
    def test_series_table_and_export(self):
        file = self.dir / "plan.json"
        file.write_text(json.dumps({"5": {"seeds": [101], "facts": 4, "changed": 2}, "6": {"seeds": [101], "facts": 3},
                                    "7": {"seeds": [101], "facts": 5}, "7@big": {"seeds": [101], "facts": 8}}))
        plan = series.read_plan(file)
        code = series.run_series("p", ["md-folder"], (), (), trial=True, plan=plan, say=self.said.append)
        self.assertEqual(code, 0, self.said)
        listed = series.rows("p", self.lab)
        self.assertEqual([(r["test"], r["control"], r.get("arm")) for r in listed],
                         [("5", True, None), ("5", False, None), ("6", True, "old"), ("6", True, "new"),
                          ("6", False, None), ("7", False, None), ("7", False, None)])
        self.assertEqual({r["verdict"] for r in listed}, {"held"}, self.said)
        self.assertIn("[7/7] md-folder 7 seed 101 run", self.said[-1])
        calls = len(self.calls())
        series.run_series("p", ["md-folder"], (), (), trial=True, plan=plan, say=self.said.append)
        self.assertEqual(len(self.calls()), calls, "finished runs are skipped")
        text = report.table(series_name="p")
        self.assertIn("test 7, size", text)
        self.assertNotIn("control:", text)
        who = ({str(Path.home())}, {"Secret-Box"}, {"zzsecretuser"})
        self.assertEqual(export.export("p", self.dir / "out", who=who), 7)

    def test_the_plans_of_tests_5_to_7(self):
        plan = {**series.read_plan(runner.REPO / "docs" / "plan-56.json"), **series.read_plan(runner.REPO / "docs" / "plan-7.json")}
        self.assertEqual({key: (seeds, settings["facts"]) for key, (seeds, settings) in plan.items()},
                         {"5": ([101, 102, 103], 20), "5k": ([101, 102, 103], 20), "6": ([101, 102, 103], 20),
                          "7": ([101, 102], 100), "7@1000": ([101, 102], 1000), "7@10000": ([101], 10000)})


if __name__ == "__main__":
    unittest.main()
