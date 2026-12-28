"""The judgement of test 9 over small hand-written run folders. No model and no tested system."""
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "details", Path(__file__).resolve().parent.parent / "scripts" / "details.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)

M = {m["id"]: m for m in D.messages()}
NOON = "2026-12-25T12:00:00+00:00"
AT = 1_798_200_000.0  # about noon of that day


def call(system_text, user_text, answer, start, name=None):
    form = {"type": "json_schema", "json_schema": {"name": name}} if name else {"type": "json_object"}
    return {"path": "/v1/chat/completions", "start": start, "status": 200,
            "request": {"temperature": 0, "response_format": form,
                        "messages": [{"role": "system", "content": system_text},
                                     {"role": "user", "content": user_text}]},
            "answer": {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}}


def folder(test, system, ids, dump, calls=(), errors=(), search=None, unsaved=(), readings=None, added=None):
    run = Path(tempfile.mkdtemp())
    test.addCleanup(shutil.rmtree, run)
    D.C.write_json(run / "run.json", {"system": system, "seed": 1, "pilot": True, "messages": ids,
                                      "status": "complete"})
    saves = [{"id": name, "start": AT + 100 * n, "end": AT + 100 * n + 50, "seconds": 2.0,
              "error": "Boom" if name in errors else None,
              "answer": {"results": [{"id": i} for i in (added or {}).get(name, [])]}} for n, name in enumerate(ids) if name not in unsaved]
    views = ([{"when": "dump", **dump}] if dump is not None else []) + \
        ([{"when": "search", "results": search}] if search else [])
    for name, rows in (("saves", saves), ("proxy", calls), ("views", views)):
        (run / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    if readings:
        D.C.write_json(run / "readings.json", readings)
    return run


def outcomes(result, level):
    return {m["id"]: m["outcomes"][level] for m in result["messages"]}


def messages_rows(*ids):
    return [{"id": f"s-{i}", "role": "user", "content": M[i]["text"]} for i in ids]


class Messages(unittest.TestCase):
    def test_every_message_matches_its_own_patterns(self):
        self.assertEqual(len(M), 30)
        self.assertEqual([i for i, m in M.items() if not D.covers(m["text"], m)], [])
        self.assertEqual(len({m["anchor"][0] for m in M.values()}), 30)

    def test_plan(self):
        self.assertEqual(len(D.plan(1, True)), 5)
        self.assertEqual(D.plan(1, False), D.plan(1, False))
        self.assertNotEqual(D.plan(1, False), D.plan(2, False))
        self.assertEqual({m["id"] for m in D.plan(2, False)}, set(M))


class Outcomes(unittest.TestCase):
    ids = ["revised-1", "except-1", "until-1", "not-1", "condition-1"]

    def test_mem0(self):
        listing = [{"memory": M["revised-1"]["text"]},
                   {"memory": "Brightwater customers get the newsletter"},
                   {"id": "n", "memory": "Norway is excluded"},  # of the same save as the one above: shared
                   {"memory": "Fennimore Books has a discount code"},
                   {"memory": "Mr. Drummond has a work phone"}]
        calls = [call("You are a Memory Extractor", "x", {"memory": [{"text": "Fennimore code works until Friday"}]},
                      AT + 201),
                 call("You are a Memory Extractor", "x", {"memory": [{"text": "Drummond has a phone"}]}, AT + 301),
                 call("You are a Memory Extractor", "x", {"memory": []}, AT + 401)]
        dump = {"listing": listing, "messages": messages_rows("until-1", "not-1")}
        result = D.judge(folder(self, "mem0", self.ids, dump, calls, added={"except-1": ["n"]}))
        self.assertEqual(outcomes(result, "memories"), {
            "revised-1": "kept", "except-1": "unclear", "until-1": "lost, source stored",
            "not-1": "lost, source stored", "condition-1": "gone"})
        self.assertEqual({m["id"]: m["steps"].get("memories") for m in result["messages"]}, {
            "revised-1": None, "except-1": None, "until-1": "later step", "not-1": "extraction",
            "condition-1": "extraction"})

    def test_saves_that_failed_or_did_not_happen(self):
        ids = ["revised-1", "except-1"]
        result = D.judge(folder(self, "mem0", ids, {"listing": []}, errors=["revised-1"], unsaved=["except-1"]))
        self.assertEqual(outcomes(result, "memories"), {"revised-1": "not saved", "except-1": "not run"})
        result = D.judge(folder(self, "mem0", ids, None))
        self.assertEqual(outcomes(result, "memories"), {"revised-1": "not run", "except-1": "not run"})

    def test_graphiti_levels_links_and_end_dates(self):
        ids = self.ids
        episodes = [{"uuid": f"e-{i}", "content": M[i]["text"]} for i in ids]
        def edge(i, fact, invalid=None, expired=None):
            return {"fact": fact, "episodes": [f"e-{i}"], "valid_at": NOON, "invalid_at": invalid,
                    "expired_at": expired}
        edges = [edge("until-1", "The Fennimore code works until Friday", "2027-01-08T00:00:00+00:00", NOON),
                 edge("revised-1", "The revised Halden quote is to be paid", None, NOON),  # replaced
                 edge("except-1", "The newsletter goes to Brightwater customers")]
        entities = [{"name": "Halden Print", "summary": "Pay the revised quote.", "episodes": ["e-revised-1"]},
                    {"name": "Brightwater", "summary": "A company.", "episodes": []}]
        dump = {"episodes": episodes, "edges": edges, "entities": entities}
        result = D.judge(folder(self, "graphiti", ids, dump))
        self.assertEqual(outcomes(result, "facts"), {
            "revised-1": "lost, source linked", "except-1": "lost, source linked", "until-1": "kept",
            "not-1": "lost, source stored", "condition-1": "lost, source stored"})
        self.assertEqual(outcomes(result, "entities")["revised-1"], "kept")
        self.assertEqual(outcomes(result, "entities")["except-1"], "lost, source stored")
        self.assertEqual(result["messages"][0]["best"], "kept")

    def test_changed_by_a_wrong_year(self):
        text = "Code for Fennimore Books is valid until January 8, "
        for year, outcome in (("2026", "changed"), ("2027", "kept")):
            result = D.judge(folder(self, "mem0", ["until-1"], {"listing": [{"memory": text + year}]},
                                    search={"until-1": [text + year]}))
            self.assertEqual(outcomes(result, "memories"), {"until-1": outcome})
            self.assertEqual(result["messages"][0]["search"]["detail"], True if outcome == "kept" else "changed")
        self.assertFalse(D.altered("until Friday 8 January | When: 2026-12-26T01:29:32", M["until-1"]))
        self.assertFalse(any(D.altered(m["text"], m) for m in M.values()))
        edge = {"fact": M["until-1"]["text"], "episodes": ["e"], "valid_at": NOON,
                "invalid_at": "2026-01-08T00:00:00Z", "expired_at": NOON}
        dump = {"episodes": [{"uuid": "e", "content": M["until-1"]["text"]}], "edges": [edge], "entities": []}
        self.assertEqual(outcomes(D.judge(folder(self, "graphiti", ["until-1"], dump)), "facts"), {"until-1": "changed"})
        edge["invalid_at"] = NOON  # replaced by something else
        self.assertEqual(outcomes(D.judge(folder(self, "graphiti", ["until-1"], dump)), "facts"),
                         {"until-1": "lost, source linked"})

    def test_hindsight_observation_links_through_its_facts(self):
        ids = ["except-1"]
        documents = [{"id": "d1", "original_text": M["except-1"]["text"]}]
        listing = [{"id": "f", "text": "Newsletter for Brightwater customers", "fact_type": "world",
                    "state": "valid", "document_id": "d1"},
                   {"id": "o", "text": "Brightwater customers outside Norway get the newsletter",
                    "fact_type": "observation", "state": "valid", "source_memory_ids": ["f"]}]
        dump = {"documents": documents, "listing": listing}
        result = D.judge(folder(self, "hindsight", ids, dump))
        self.assertEqual(result["messages"][0]["outcomes"], {"raw": "lost, source linked", "observations": "kept"})
        listing[1].update(text="A newsletter exists for Brightwater", state="valid")
        listing[0]["document_id"] = None
        result = D.judge(folder(self, "hindsight", ids, {"documents": documents, "listing": listing}))
        self.assertEqual(set(result["messages"][0]["outcomes"].values()), {"lost, source stored"})

    def test_control_search_and_reading(self):
        ids = ["except-1", "not-1"]
        dump = {"listing": [{"id": "a", "text": M["except-1"]["text"] + "\n"}]}
        search = {"except-1": ["other", M["except-1"]["text"]], "not-1": ["Drummond", "work phone: do not call"]}
        result = D.judge(folder(self, "markdown", ids, dump, search=search, readings={"not-1": {"records": {"note": "x", "outcome": "kept"}}}))
        self.assertEqual(outcomes(result, "records"), {"except-1": "kept", "not-1": "gone"})
        self.assertEqual(result["messages"][0]["search"], {"detail": True, "source": True})
        self.assertEqual(result["messages"][1]["search"], {"detail": "split", "source": False})
        self.assertEqual(result["messages"][1]["reading"]["records"]["note"], "x")
        self.assertEqual(result["messages"][1]["by_hand"], {"records": "kept"})
        self.assertIn("CONTROL DID NOT KEEP ALL", D.summary(result))


if __name__ == "__main__":
    unittest.main()
