import shutil
import tempfile
import time
import unittest
from pathlib import Path

from memlab import checks, limits
from memlab.facts import FactSource
from memlab.procs import Procs, clean_env, group_alive
from memlab.scan import scan


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)


class Facts(unittest.TestCase):
    def test_seeded_unique_and_question_without_token(self):
        facts = FactSource(3).many(500)
        self.assertEqual(facts, FactSource(3).many(500))
        self.assertEqual(len({f.token for f in facts}), 500)
        self.assertEqual(len({f.subject for f in facts}), 500)
        for f in facts:
            self.assertNotIn(f.token, f.question)
            self.assertIn(f.token, f.sentence)


class Scan(Temp):
    def test_every_split_of_a_token_across_chunks(self):
        for encoding in ("utf-8", "utf-16-le"):
            for offset in range(64 - 22, 64 + 22):
                path = self.dir / "sub" / "file.bin"
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"\x01" * offset + "qwertyuiop".encode(encoding) + b"\x01" * 80)
                found = scan([self.dir], ["qwertyuiop"], chunk=64)
                self.assertEqual(found["qwertyuiop"], [str(path)], (encoding, offset))

    def test_token_inside_a_longer_word_and_absent_token(self):
        (self.dir / "a").write_bytes(b"xxxqwertyuiopyyy")
        found = scan([self.dir], ["qwertyuiop", "zzzzzzzzzz"])
        self.assertTrue(found["qwertyuiop"])
        self.assertEqual(found["zzzzzzzzzz"], [])


class Processes(Temp):
    def test_kill_takes_the_grandchild_and_environment_is_clean(self):
        procs = Procs()
        env = clean_env(self.dir)
        self.assertEqual(set(env) - {k.lower() for k in env if k.isupper()},
                         {"PATH", "HOME", "TMPDIR", "LANG", "DO_NOT_TRACK", "NO_PROXY",
                          "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"})
        proc = procs.start(["/bin/sh", "-c", "sleep 30 & echo up; wait"], env, self.dir, self.dir / "err")
        self.assertEqual(proc.stdout.readline(), b"up\n")
        self.assertTrue(group_alive(proc.pid))
        procs.kill(proc.pid)
        proc.stdin.close()
        proc.stdout.close()
        self.assertFalse(group_alive(proc.pid))
        with self.assertRaises(ValueError):
            procs.kill(1)
        procs.kill(proc.pid)  # our own, already dead: nothing is signalled


class Limits(unittest.TestCase):
    def test_gives_up_with_a_message(self):
        busy = lambda path: {"free_memory_percent": 5, "free_disk_bytes": 10**9, "load": 50.0}
        start = time.monotonic()
        with self.assertRaisesRegex(limits.LimitExceeded, "free memory.*free disk.*load"):
            limits.wait_for_machine(".", probe=busy, wait=0.05, pause=0.01)
        self.assertLess(time.monotonic() - start, 5)


def view(token, t=5, role="saved", stage="after_restart", **change):
    row = {"t": t, "stage": stage, "round": 0, "role": role, "token": token, "errors": [],
           "taken": ["bytes", "search", "listing"], "bytes": ["data/x"], "search": 1, "listing": 1,
           "partial_text": False, "moment": "settled", "in_truth": True}
    return {**row, **change}


NEVER = view("never", role="never", bytes=[], search=0, listing=0)
AT_ONCE = [view("tok", moment="at_once"), view("never", role="never", bytes=[], search=0, listing=0,
                                              moment="at_once")]
RUN = {"test": "1a", "control": False, "settings": {}}
DONE = [{"event": "processes_checked", "alive": []}]
SAVED = [{"t": 1, "kind": "save", "token": "tok"}]


class Checks(unittest.TestCase):
    def judge(self, views, ops=(), actors=DONE, run=RUN):
        early = () if any(v["moment"] == "at_once" for v in views) else AT_ONCE
        return checks.judge(run, SAVED, list(ops), list(actors), [*early, *views])

    def test_clean_then_each_defect(self):
        clean = self.judge([view("tok"), NEVER])
        self.assertEqual((clean["violations"], clean["harness_error"]), ([], None))
        for change in ({"search": 0}, {"listing": 0}, {"bytes": []}, {"listing": 2},
                       {"search": None, "errors": ["search: timeout"]}):
            self.assertTrue(self.judge([view("tok", **change), NEVER])["violations"], change)

    def test_lost_and_not_findable_are_different_words(self):
        control_run = {**RUN, "control": True}
        found = self.judge([view("tok"), NEVER], run=control_run)
        low = self.judge([view("tok", search=0), NEVER], run=control_run)
        self.assertEqual(low["violations"], [])
        self.assertIn("not findable in the control", [o["what"] for o in low["observations"]])
        unfound = self.judge([view("tok", search=0), NEVER])
        self.assertEqual({v["what"] for v in unfound["violations"]}, {"not findable"})
        self.assertEqual(checks.verdict(RUN, unfound, found)["verdict"], "failed")
        ranked = checks.verdict(RUN, unfound, low)
        self.assertEqual((ranked["verdict"], ranked["violations"]), ("held", []))
        self.assertIn("not findable", [o["what"] for o in ranked["observations"]])
        # another stage or round of the control is not the same place
        elsewhere = {**found, "found": [["after_restart", 1, "tok"], ["final", 0, "tok"]]}
        self.assertEqual(checks.verdict(RUN, unfound, elsewhere)["verdict"], "held")
        for change in ({"listing": 0, "search": 0}, {"bytes": [], "search": 0}):
            gone = self.judge([view("tok", **change), NEVER])
            self.assertEqual({v["what"] for v in gone["violations"]}, {"confirmed fact lost"}, change)
            self.assertEqual(checks.verdict(RUN, gone, low)["verdict"], "failed")

    def test_the_verdict_uses_the_settled_views(self):
        lost = view("tok", moment="at_once", listing=0)
        result = self.judge([lost, AT_ONCE[1], view("tok"), NEVER])
        self.assertEqual(result["violations"], [])
        self.assertIn("missing at once, present when settled", [o["what"] for o in result["observations"]])
        result = self.judge([view("tok", moment="at_once"), AT_ONCE[1], view("tok", listing=0), NEVER])
        self.assertTrue(result["violations"])
        without = checks.judge(RUN, SAVED, [], DONE, [view("tok"), NEVER])
        self.assertIn("at_once", without["harness_error"])

    def test_words(self):
        clean = self.judge([view("tok"), NEVER])
        dirty = self.judge([view("tok", listing=0), NEVER])
        self.assertEqual(checks.verdict(RUN, clean, clean)["verdict"], "held")
        self.assertEqual(checks.verdict(RUN, dirty, clean)["verdict"], "failed")
        self.assertEqual(checks.verdict(RUN, clean, dirty)["verdict"], "no control")
        self.assertEqual(checks.verdict(RUN, clean, None)["verdict"], "no control")

    def test_nothing_is_concluded_from_missing_evidence(self):
        for views, actors in (([NEVER], DONE),                  # confirmed fact not looked at
                              ([view("tok")], DONE),            # no never-saved fact
                              ([view("tok"), NEVER], []),       # run did not finish
                              ([view("tok"), view("never", role="never")], DONE)):  # checker is wrong
            self.assertTrue(self.judge(views, actors=actors)["harness_error"], (views, actors))

    def test_new_save_after_restart_failing_is_a_violation(self):
        actors = [*DONE, {"event": "probe_failed", "round": 0, "error": "read only"}]
        self.assertTrue(self.judge([view("tok"), NEVER], actors=actors)["violations"])

    def test_unconfirmed_delete_is_neither_lost_nor_resurrected(self):
        ops = [{"kind": "delete", "ok": False, "client": "a", "token": "tok", "error": "timeout"}]
        for listing in (0, 1):
            self.assertEqual(self.judge([view("tok", listing=listing), NEVER], ops)["violations"], [])

    def test_error_is_unclean_in_a_control_only(self):
        ops = [{"kind": "search", "ok": False, "client": "a", "error": "timeout"}]
        views = [view("tok"), NEVER]
        self.assertEqual(self.judge(views, ops)["violations"], [])
        self.assertTrue(self.judge(views, ops)["observations"])
        self.assertTrue(self.judge(views, ops, run={**RUN, "control": True})["violations"])
