"""The self-test of docs/HARNESS.md: correct toy holds everywhere, every broken toy is caught."""
import contextlib
import io
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from memlab import checks, report, runner
from memlab.__main__ import main
from memlab.procs import group_alive
from memlab.runlog import read_json, read_rows

from .toys import systems  # noqa: F401  (registers the toys)

SMALL = {"1a": {"facts": 5}, "1b": {"facts": 3, "rounds": 6}, "2a": {"facts": 6},
         "2b": {"rounds": 4}, "3": {"facts": 2}, "4": {"facts": 4}}
QUICK = {"3": {"limit": 4.0, "control_seconds": 1.0}}
REPORT = []


def setUpModule():
    global LAB
    LAB = Path(tempfile.mkdtemp())


def tearDownModule():
    shutil.rmtree(LAB)
    print("\ntoy             test control     fault          seconds (control + fault)")
    for row in REPORT:
        print("{:<15} {:<4} {:<11} {:<14} {:.1f} + {:.1f}".format(*row))


class SelfTest(unittest.TestCase):
    def pair(self, mode, test):
        results = []
        for control in (True, False):
            start = time.monotonic()
            folder, result = runner.run_one(f"toy-{mode}", test, control, 1, lab=LAB, preflight=False,
                                            extra=QUICK.get(test), **SMALL[test])
            results.append((folder, result, time.monotonic() - start))
            self.assertIsNone(result["harness_error"])
            for actor in read_rows(folder, "actors"):
                if actor["event"] == "start":
                    self.assertFalse(group_alive(actor["pid"]))
        REPORT.append((f"toy-{mode}", test, results[0][1]["verdict"], results[1][1]["verdict"],
                       results[0][2], results[1][2]))
        return results

    def check(self, mode, test, control_word, fault_word, *what):
        control, fault = self.pair(mode, test)
        self.assertEqual(control[1]["verdict"], control_word, control[1]["violations"])
        self.assertEqual(fault[1]["verdict"], fault_word, fault[1]["violations"])
        found = {v["what"] for v in fault[1]["violations"]}
        for expected in what:
            self.assertIn(expected, found)
        return fault

    def notes(self, result, what):
        return [o for o in result["observations"] if o["what"] == what]

    # the correct toy
    def test_correct_1a(self):
        folder, result, _ = self.check("correct", "1a", "held", "held")
        self.assertLess(self.notes(result, "stop after the last answer")[0]["delay_s"], 0.05)

    def test_correct_1b(self):
        folder, result, _ = self.check("correct", "1b", "held", "held")
        stops = self.notes(result, "stops during a save")[0]
        self.assertLess(stops["answered_first"], stops["rounds"], "no save was really interrupted")

    def test_correct_2a(self):
        _, result, _ = self.check("correct", "2a", "held", "held")
        self.assertGreater(self.notes(result, "overlapping writes")[0]["count"], 0)

    def test_correct_2b(self):
        self.check("correct", "2b", "held", "held")

    def test_correct_3(self):
        self.check("correct", "3", "held", "held")

    def test_correct_4(self):
        _, result, _ = self.check("correct", "4", "held", "held")
        self.assertEqual(self.notes(result, "bytes left after a delete"), [])

    # correct, but the last write is only recovered by settle()
    def test_recovers_in_settle(self):
        _, result, _ = self.check("lazy", "1a", "held", "held")
        views = {o["view"] for o in self.notes(result, "missing at once, present when settled")}
        self.assertEqual(views, {"search", "listing", "in_truth"})
        self.check("lazy", "1b", "held", "held")

    # the broken toys
    def test_answers_before_writing(self):
        folder, result, _ = self.check("early", "1a", "held", "failed", "confirmed fact lost")
        self.assertEqual({v["token"] for v in result["violations"]},
                         {read_rows(folder, "confirmed")[4]["token"]}, "only the last one is lost")

    def test_tears_a_record(self):
        self.check("tear", "1b", "held", "failed", "interrupted save left a partial fact")

    def test_rewrites_without_lock(self):
        self.check("rewrite", "2a", "held", "failed", "confirmed fact lost")

    def test_indexes_late(self):
        _, result, _ = self.check("late", "3", "held", "held")
        self.assertGreater(self.notes(result, "delay before findable")[0]["median_s"], 1.8)

    def test_indexes_never(self):
        self.check("never", "3", "held", "failed", "never found by search")

    def test_keeps_deleted_in_search(self):
        _, result, _ = self.check("keepsearch", "4", "held", "failed", "deleted fact returned")
        self.assertEqual({v["view"] for v in result["violations"]}, {"search"})

    def test_brings_deleted_back(self):
        _, result, _ = self.check("resurrect", "4", "held", "failed", "deleted fact returned")
        self.assertEqual({v["stage"] for v in result["violations"]}, {"after_restart"})

    # lost is not the same as ranked low
    def test_ranks_some_facts_below_the_top_ten(self):
        results = []
        for control in (True, False):
            _, result = runner.run_one("toy-unranked", "1a", control, 1, facts=14, lab=LAB, preflight=False)
            self.assertEqual((result["verdict"], result["violations"]), ("held", []))
            results.append(result)
        self.assertTrue(self.notes(results[0], "not findable in the control"))
        self.assertTrue(self.notes(results[1], "not findable"))

    def test_loses_its_index(self):
        _, result, _ = self.check("forgets", "1a", "held", "failed", "not findable")
        self.assertEqual({v["what"] for v in result["violations"]}, {"not findable"})

    def test_saves_twice(self):
        for test in ("1a", "1b", "2a", "3", "4"):
            with self.subTest(test=test):
                control, fault = self.pair("twice", test)
                self.assertEqual(control[1]["verdict"], "no control")
                self.assertEqual(fault[1]["verdict"], "no control")
                self.assertIn("duplicate", {v["what"] for v in control[1]["violations"]})

    def test_two_writers_adding_copies_is_failed(self):
        run, clean = {"test": "2b", "control": False}, {"violations": [], "harness_error": None}
        own = {**clean, "observations": [], "copies": {"x": 2}}
        self.assertEqual(checks.verdict(run, own, {**clean, "copies": {"x": 1}})["verdict"], "failed")
        self.assertEqual(checks.verdict(run, own, {**clean, "copies": {"x": 2}})["verdict"], "held")


class Commands(unittest.TestCase):
    def test_a_system_that_dies_by_itself_is_not_our_error(self):
        from memlab import adapters
        from .toys.systems import Toy

        class Dies(Toy):
            name = "toy-dies"

            def open_client(self, label):
                client = super().open_client(label)
                search = client.search

                def die_then_search(*args):
                    client._proc.kill()
                    return search(*args)

                client.search = die_then_search
                return client

        adapters.register(Dies)
        lab = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, lab)
        for test in ("2a", "4"):
            folder, result = runner.run_one("toy-dies", test, True, 1, facts=2, lab=lab, preflight=False)
            self.assertIsNone(result["harness_error"])
            self.assertEqual(result["verdict"], "no control")
            self.assertTrue([o for o in read_rows(folder, "ops") if not o["ok"] and o["kind"] == "search"])

    def test_rejudge_table_and_a_start_failure(self):
        lab = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, lab)
        for control in (True, False):
            folder, first = runner.run_one("toy-correct", "1a", control, 1, facts=3, lab=lab, preflight=False)
        (folder / "verdict.json").unlink()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["rejudge", str(folder)]), 0)
        self.assertIn(": held", out.getvalue())
        self.assertEqual(read_json(folder / "verdict.json"), first)
        # a confirmed fact removed from the evidence turns into a failure on rejudging
        views = folder / "views.jsonl"
        rows = read_rows(folder, "views")
        next(r for r in rows if r["role"] == "saved" and r["moment"] == "settled")["listing"] = 0
        views.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertEqual(runner.rejudge(folder)["verdict"], "failed")
        self.assertIn("failed", report.table(lab))

        from memlab import adapters
        from .toys.systems import Toy

        class Broken(Toy):
            name = "toy-no-start"
            mode = "correct"

            def open_client(self, label):
                self.data = Path("/dev/null/x")
                return super().open_client(label)

        adapters.register(Broken)
        folder, result = runner.run_one("toy-no-start", "1a", True, 1, lab=lab, preflight=False)
        self.assertEqual(result["verdict"], "no control")
        self.assertIn("Error", result["violations"][0]["error"])

    def test_query_for_is_used_and_must_not_contain_the_token(self):
        from memlab import adapters
        from .toys.systems import Toy

        class Subject(Toy):
            name = "toy-subject"

            def query_for(self, fact):
                return fact.subject

        class Cheats(Toy):
            name = "toy-cheats"

            def query_for(self, fact):
                return fact.sentence

        adapters.register(Subject)
        adapters.register(Cheats)
        lab = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, lab)
        _, result = runner.run_one("toy-subject", "1a", True, 1, facts=2, lab=lab, preflight=False)
        self.assertEqual(result["verdict"], "held", result)
        _, result = runner.run_one("toy-cheats", "1a", True, 1, facts=2, lab=lab, preflight=False)
        self.assertEqual(result["verdict"], "harness error")
        self.assertIn("contains the token", result["harness_error"])

    def test_our_own_crash_is_a_harness_error(self):
        from memlab import adapters
        from .toys.systems import Toy

        class Bug(Toy):
            name = "toy-bug"

            def data_paths(self):
                raise ZeroDivisionError("bug in an adapter")

        adapters.register(Bug)
        lab = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, lab)
        folder, result = runner.run_one("toy-bug", "1a", False, 1, facts=2, lab=lab, preflight=False)
        self.assertEqual(result["verdict"], "harness error")
        for actor in read_rows(folder, "actors"):
            if actor["event"] == "start":
                self.assertFalse(group_alive(actor["pid"]))


class Rules(unittest.TestCase):
    """docs/RULES.md: the two results that stand apart, and `one process only`."""

    def setUp(self):
        self.lab = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.lab)

    def pair(self, mode, test):
        return [runner.run_one(f"toy-{mode}", test, control, 1, lab=self.lab, preflight=False, **SMALL[test])
                for control in (True, False)]

    def test_settle_that_fails_is_only_an_observation(self):
        (_, control), (folder, fault) = self.pair("stuck", "1a")
        self.assertEqual((control["verdict"], fault["verdict"]), ("held", "held"), fault["violations"])
        for result in (control, fault):
            self.assertEqual(result["background_unfinished"], 2)  # after the restart and after the probe
        note = next(o for o in fault["observations"] if o["what"] == "background work not finished")
        self.assertEqual((note["client"], note["stage"], note["round"]), ("a", "after_restart", 0))
        self.assertIn("still pending", note["error"])
        self.assertIn("seconds", note)
        self.assertTrue([v for v in read_rows(folder, "views") if v["moment"] == "settled"])
        self.assertIn("background work not finished: control 1/1 runs, fault 1/1 runs", report.table(self.lab))

    def test_1b_settle_limits(self):
        folder, _ = runner.run_one("toy-correct", "1b", True, 1, lab=self.lab, preflight=False, facts=2, rounds=3)
        limits = {(o["round"], o["limit"]) for o in read_rows(folder, "ops") if o["kind"] == "settle"}
        self.assertEqual(limits, {(0, 15.0), (1, 15.0), (2, 60.0)})

    def test_search_by_meaning_that_misses_a_fact_after_a_kill(self):
        (_, control), (folder, fault) = self.pair("vague", "1a")
        self.assertEqual((control["verdict"], fault["verdict"]), ("held", "held"), fault["violations"])
        self.assertEqual((control["meaning_missing"], fault["meaning_missing"]), (0, 1))
        missing = [o for o in fault["observations"] if o["what"] == "missing from search by meaning"]
        self.assertEqual([o["token"] for o in missing], [read_rows(folder, "confirmed")[4]["token"]])
        self.assertIn("missing by meaning: 1 facts in 1/1 runs", report.table(self.lab))

    def test_error_of_search_by_meaning_is_not_a_violation(self):
        from memlab import adapters
        from memlab.adapter import ClientError
        from .toys.systems import Toy

        class Fails(Toy):
            name, mode = "toy-meaning-fails", "vague"

            def open_client(self, label):
                client = super().open_client(label)

                def fail(*args):
                    raise ClientError("no model")

                client.search_meaning = fail
                return client

        adapters.register(Fails)
        _, result = runner.run_one(Fails.name, "1a", True, 1, lab=self.lab, preflight=False, facts=2)
        self.assertEqual((result["verdict"], result["violations"]), ("held", []))
        self.assertIn("search by meaning error", {o["what"] for o in result["observations"]})

    def test_one_process_only(self):
        words = {"2a": ("one process only", "one process only"), "2b": ("held", "one process only")}
        for mode in ("solo", "solosave"):
            for test, expected in words.items():
                with self.subTest(mode=mode, test=test):
                    (_, control), (_, fault) = self.pair(mode, test)
                    for result, word in zip((control, fault), expected):
                        self.assertIsNone(result["harness_error"])
                        self.assertEqual((result["verdict"], result["violations"]), (word, []),
                                         result["observations"])
                    self.assertIn("already open", fault["refused"])
        self.assertIn("one process only 1/1", report.table(self.lab))
        self.assertNotIn("control:", report.table(self.lab))

    def test_a_refused_second_copy_is_not_a_refused_process(self):
        (_, control), (_, fault) = self.pair("unique", "2b")
        self.assertEqual((control["verdict"], fault["verdict"]), ("held", "held"), fault["violations"])

    def test_refusal_in_one_run_only_or_with_a_loss_gets_the_usual_words(self):
        clean = {"violations": [], "observations": [], "copies": {}, "harness_error": None, "refused": None}
        start = {"what": "store did not open", "client": "b", "error": "locked", "refusal": True}
        refused = {**clean, "violations": [start], "refused": "locked"}
        lost = {"what": "confirmed fact lost", "token": "t", "stage": "after_restart", "round": 0}

        def word(own, control, test="2a"):
            return checks.verdict({"test": test, "control": False}, own, control)["verdict"]

        self.assertEqual(word(refused, refused), "one process only")
        self.assertEqual(word(refused, clean), "failed")
        self.assertEqual(word(clean, refused), "no control")
        self.assertEqual(word({**refused, "violations": [start, lost]}, refused), "no control")
        self.assertEqual(word(refused, clean, "2b"), "one process only")
        self.assertEqual(word({**refused, "violations": [start, lost]}, clean, "2b"), "failed")

    def test_a_timeout_is_not_a_refusal(self):
        ops = [{"kind": "save", "client": "a", "token": "t", "ok": True}]
        actors = [{"event": "start_failed", "client": "b", "error": "timeout; stderr: "}]
        self.assertIsNone(checks._refusal("2a", ops, actors))
