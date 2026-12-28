"""The pure parts of test 10 (scripted answers): comparisons, verdict words, warnings, the fixed answers. No system."""
import importlib.util
import json
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "scripted_rows", Path(__file__).resolve().parent.parent / "scripts" / "scripted_rows.py")
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)


def warning(message, logger="graphiti_core.x", level="WARNING"):
    return {"logger": logger, "level": level, "message": message}


class Verdict(unittest.TestCase):
    def test_words(self):
        self.assertEqual(S.verdict_of(3, 3, 3, True, False), "system's code")
        self.assertEqual(S.verdict_of(1, 3, 3, False, False), "system's code (1/3)")
        self.assertEqual(S.verdict_of(0, 0, 3, True, False), "not reproduced")
        self.assertEqual(S.verdict_of(0, 3, 3, True, False), S.THIRD)
        self.assertEqual(S.verdict_of(0, 3, 3, True, True), "needs the model")
        self.assertEqual(S.verdict_of(0, 3, 3, False, False), "needs the model")

    def test_warning_of_both_arms_is_not_a_notice_of_the_wrong_answer(self):
        right = [warning("Materialized 1 dangling edge endpoint node(s) for group_id=memlab")]
        recorded = right + [warning("property missing", "neo4j.notifications")]
        self.assertEqual(S.new_warnings(recorded, right), [])
        recorded.append(warning("LLM returned invalid duplicate_facts idx values [3]"))
        self.assertEqual(len(S.new_warnings(recorded, right)), 1)

    def test_times_do_not_make_a_warning_new(self):
        a = warning("2026-12-27 17:55:49,943 - WARNING - x - took 1.5 s", "server log save-1.log")
        b = warning("2026-12-27 18:01:02,001 - WARNING - x - took 2.0 s", "server log save-1.log")
        self.assertEqual(S.new_warnings([a], [b]), [])


class Comparisons(unittest.TestCase):
    def test_weekday_against_date(self):
        self.assertTrue(S.weekday_mismatches({"text": "valid until Friday, January 8, 2026"}))
        self.assertTrue(S.weekday_mismatches({"what": "until Friday 8 January", "when": "2026-01-08"}))
        self.assertFalse(S.weekday_mismatches({"text": "valid until Friday, January 8, 2027"}))
        self.assertFalse(S.weekday_mismatches({"text": "valid until Friday 8 January"}))  # no year: nothing to compare
        self.assertFalse(S.weekday_mismatches({"text": "until January 8, 2026"}))  # no weekday

    def test_recorded_answers(self):
        true = {c["id"]: {k for k, v in S.recorded_comparisons(c).items() if v} & set(c["decisive"])
                for c in S.cases()}
        self.assertEqual(true["t9/graphiti/until-2"], {"end_before_start"})
        self.assertEqual(true["t9/mem0/until-1"], set())  # a weekday in a sentence is text, not a field
        self.assertEqual(true["t9/hindsight-raw/until-1"], set())
        self.assertEqual(true["t9/mem0/until-4"], set())
        self.assertEqual(true["t8/graphiti-old/both-lists"], {"duplicate_and_contradicted"})
        self.assertEqual(true["t8/graphiti-old/entity-merged"], {"edge_to_itself_after_resolution"})
        self.assertEqual(true["t9/graphiti/amount-4"], set())


def mem0_request(message):
    return {"messages": [{"role": "system", "content": "You are a Memory Extractor."},
                         {"role": "user", "content": f"## New Messages\nuser: {message}"}]}


class Answers(unittest.TestCase):
    def answer(self, ident, arm):
        script = S.Script(S.find_case(ident), arm)
        content, source, _ = script.answer(0, mem0_request(script.saves[0]))
        return json.loads(content)["memory"], source

    def test_recorded_is_copied_and_right_changes_the_year_only(self):
        recorded, source = self.answer("t9/mem0/until-2", "recorded")
        right, _ = self.answer("t9/mem0/until-2", "right")
        self.assertIn("2026", recorded[0]["text"])
        self.assertEqual(right[0]["text"], recorded[0]["text"].replace("2026", "2027"))
        self.assertRegex(source, r"records/details-1/.+ line \d+")

    def test_an_unknown_call_raises(self):
        script = S.Script(S.find_case("t9/mem0/until-2"), "right")
        with self.assertRaises(S.Unexpected):
            script.answer(0, {"messages": [{"role": "user", "content": "rank these"}]})
        with self.assertRaises(S.Unexpected):  # the message of the running save is not in the prompt
            script.answer(0, mem0_request("something else"))

    def test_every_quote_is_in_the_recorded_requests(self):
        for c in S.cases():
            script = S.Script(c, "right")
            seen = "\n".join(m["content"] for rec in script.wrong_record + (script.kept_record or [])
                             for found in rec.values() for x in found for m in x[2]["messages"])
            self.assertEqual([q for q in c["quotes"] if q not in seen], [], c["id"])


class Wrong(unittest.TestCase):
    def test_done_action_and_borrowed_word(self):
        def records(text):
            return {"memories": [{"text": text, "current": True}]}

        c = S.find_case("t9/mem0-order/amount-2")
        self.assertTrue(S.wrong_record(c, records("User ordered 35 chairs"), "kept")[0])
        self.assertFalse(S.wrong_record(c, records("User instructed to order 35 chairs"), "kept")[0])
        c = S.find_case("t9/mem0/condition-4")
        self.assertTrue(S.wrong_record(c, records("only when the Corvo server is down"), "kept")[0])

    def test_past_date_is_judged_by_the_date_not_by_the_anchor_word(self):
        c = S.find_case("t9/graphiti/until-1")
        records = {"facts": [{"text": "discount code works until Friday 8 January", "current": True}]}
        self.assertFalse(S.wrong_record(c, records, "unclear")[0])
        self.assertTrue(S.wrong_record(c, records, "changed", ["... [invalid_at 2026-01-08]"])[0])
        self.assertTrue(S.wrong_record(c, {"facts": []}, "gone")[0])

    def test_state_of_a_replaced_fact(self):
        old = {"fact": "has aaa", "invalid_at": None, "expired_at": None}
        new = {"fact": "now bbb", "invalid_at": None, "expired_at": None}
        self.assertEqual(S.t8_state([old, new], "aaa", "bbb"), "both plain")
        self.assertEqual(S.t8_state([{**old, "invalid_at": "x"}, new], "aaa", "bbb"), "old marked")
        self.assertEqual(S.t8_state([old], "aaa", "bbb"), "old only")


if __name__ == "__main__":
    unittest.main()
