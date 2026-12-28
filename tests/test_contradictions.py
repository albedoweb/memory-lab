"""The judgement of test 8 over small hand-written run folders. No model and no tested system."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "contradictions", Path(__file__).resolve().parent.parent / "scripts" / "contradictions.py")
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)

NOON, MIDNIGHT = "2026-12-25T12:00:00+00:00", "2026-12-25T00:00:00+00:00"


def call(system_text, user_text, answer, start, name=None, finish="stop"):
    form = {"type": "json_schema", "json_schema": {"name": name}} if name else {"type": "json_object"}
    content = answer if isinstance(answer, str) else json.dumps(answer)
    return {"path": "/v1/chat/completions", "start": start, "status": 200,
            "request": {"temperature": 0, "response_format": form,
                        "messages": [{"role": "system", "content": system_text},
                                     {"role": "user", "content": user_text}]},
            "answer": {"choices": [{"finish_reason": finish, "message": {"content": content}}]}}


# Graphiti
def g_edges(save, t, fact=None):
    return call("x", "x", {"edges": [{"source_entity_name": save["subject"], "target_entity_name": save["value"],
                                      "fact": fact or save["text"]}]}, t, "ExtractedEdges")


def g_judge(t, old_texts, contradicted=(), duplicate=()):
    offered = [{"idx": i, "fact": text} for i, text in enumerate(old_texts)]
    prompt = (f"<EXISTING FACTS>\n[]\n</EXISTING FACTS>\n<FACT INVALIDATION CANDIDATES>\n{offered}\n"
              "</FACT INVALIDATION CANDIDATES>\n<NEW FACT>\nx\n</NEW FACT>")
    return call("x", prompt, {"contradicted_facts": list(contradicted), "duplicate_facts": list(duplicate)}, t,
                "EdgeDuplicate")


def g_row(save, valid=NOON, marked=False):
    return {"fact": save["text"], "valid_at": valid, "invalid_at": NOON if marked else None, "expired_at": None}


# Mem0
def m_add(save, t, text=None):
    return call("You are a Memory Extractor", "x", {"memory": [{"text": text or save["text"]}]}, t)


# Hindsight
def h_retain(save, t):
    return call("Extract SIGNIFICANT facts", "Extract facts from the following chunk.",
                {"facts": [{"what": save["text"], "who": save["subject"]}]}, t)


def h_cons(t, offered, effect=None, text="", new=()):
    rows = [{"id": f"O{i}", "text": x} for i, x in enumerate(offered)]
    prompt = f"### New facts\n[F1] x\n\n### Existing observations\n\n{json.dumps(rows)}\n\nReturn valid json only."
    existing = [{"observation_id": "O0", "effect": effect, "text": text}] if effect else []
    return call("memory", prompt, {"facts": [{"existing": existing, "new": list(new)}], "deletes": []}, t)


def h_row(text, kind, state="valid"):
    return {"text": text, "fact_type": kind, "state": state, "invalidated_at": None}


class Folder:
    """A run folder written by hand."""

    def __init__(self, test, system, control=False):
        self.dir = Path(tempfile.mkdtemp())
        test.addCleanup(__import__("shutil").rmtree, self.dir)
        self.system, self.control = system, control
        self.plan = C.plan(1, control)
        self.listing, self.calls, self.saves = [], [], {}
        for n, save in enumerate(self.plan):
            self.saves[save["slot"], save["new"]] = {**save, "start": 100.0 * n, "end": 100.0 * n + 50,
                                                     "seconds": 2.0 + n, "error": None}

    def pair(self, slot):
        """(first save, the save that comes in its second place)."""
        return self.saves[slot, False], self.saves[slot + (6 if self.control else 0), True]

    def judge(self, status="complete"):
        C.write_json(self.dir / "run.json", {"system": self.system, "seed": 1, "control": self.control,
                                             "saves": self.plan, "status": status})
        for name, rows in (("saves", list(self.saves.values())), ("proxy", self.calls),
                           ("views", [{"when": "before", "listing": self.listing},
                                      {"when": "after", "listing": self.listing}])):
            (self.dir / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return C.judge(self.dir)


def table(result, level):
    return {s["slot"]: (s["states"][level], s["step"]) for s in result["subjects"]}


class Facts(unittest.TestCase):
    def test_same_facts_and_control_subjects(self):
        fault, control = C.plan(1, False), C.plan(1, True)
        self.assertEqual(fault, C.plan(1, False))
        self.assertEqual(fault[:6], control[:6])
        self.assertEqual([s["value"] for s in fault[6:]], [s["value"] for s in control[6:]])
        self.assertEqual(len({s["subject"] for s in control}), 12)
        self.assertEqual(len({s["attribute"] for s in fault}), 6)
        self.assertTrue(fault[6]["text"].startswith(f"The {fault[0]['attribute']} of {fault[0]['subject']} is now "))


class Graphiti(unittest.TestCase):
    def standard(self, folder, slot, valid_old=NOON, valid_new=NOON.replace("12:", "13:"), marked=False,
                 judge=(0,), offered=True):
        a, b = folder.pair(slot)
        folder.calls += [g_edges(a, a["start"] + 1), g_edges(b, b["start"] + 1),
                         g_judge(b["start"] + 2, [a["text"] if offered else "something else"], judge)]
        folder.listing += [g_row(a, valid_old, marked), g_row(b, valid_new)]
        return a, b

    def test_states_and_steps(self):
        f = Folder(self, "graphiti")
        self.standard(f, 1, marked=True)
        self.standard(f, 2, judge=())
        self.standard(f, 3, MIDNIGHT, MIDNIGHT)
        self.standard(f, 4)
        a, b = self.standard(f, 5)
        f.calls = [c for c in f.calls if c["start"] < b["start"] or c["start"] > b["end"]]
        f.calls.append(g_edges(b, b["start"] + 1, fact="something without the new value"))
        f.listing.pop()
        self.standard(f, 6, offered=False)
        self.assertEqual(table(f.judge(), "listing"), {
            1: ("old marked", None), 2: ("both plain", "judgement"), 3: ("both plain", "dates"),
            4: ("both plain", "store"), 5: ("old only", "extraction"), 6: ("both plain", "unclear")})

    def test_new_only_none_duplicate_and_unsaved(self):
        f = Folder(self, "graphiti")
        self.standard(f, 1, marked=True)
        f.listing.pop(-2)  # the old fact is gone
        self.standard(f, 2)
        del f.listing[-2:]
        self.standard(f, 3, judge=())
        f.listing.pop()
        f.calls[-1] = g_judge(f.saves[3, True]["start"] + 2, [f.saves[3, False]["text"]], duplicate=(0,))
        a, b = f.pair(4)
        f.saves[4, False]["error"] = "Boom"
        f.calls.append(call("x", "x", '{"extracted', a["start"] + 1, "ExtractedEntities", finish="length"))
        f.calls.append(call("x", "x", '{"edges"', a["start"] + 2, "ExtractedEdges", finish="length"))
        del f.saves[5, True]  # the run ended before this save
        self.standard(f, 6, NOON, None)
        result = f.judge("time limit")
        self.assertEqual(table(result, "listing"), {
            1: ("new only", "store"), 2: ("none", "store"), 3: ("old only", "judgement"),
            4: ("never saved", "extraction"), 5: ("not run", None), 6: ("both plain", "dates")})
        self.assertEqual((result["calls"]["cut"], result["calls"]["invalid"], result["status"]),
                         (2, 0, "time limit"))
        self.assertEqual(result, C.judge(f.dir))

    def test_new_fact_dropped_after_a_model_answer(self):
        f = Folder(self, "graphiti")
        self.standard(f, 1)
        f.listing.pop()
        f.calls[-1] = g_judge(f.saves[1, True]["start"] + 2, [f.saves[1, False]["text"]], (0,), (0,))
        a, b = self.standard(f, 2)
        f.listing.pop()
        prompt = ("<ENTITIES>\n" + json.dumps([{"id": 0, "name": b["attribute"]}]) + "\n</ENTITIES>\n"
                  "<EXISTING ENTITIES>\n" + json.dumps([{"candidate_id": 3, "name": b["subject"]}])
                  + "\n</EXISTING ENTITIES>")
        f.calls[-1] = call("x", prompt, {"entity_resolutions": [
            {"id": 0, "name": b["attribute"], "duplicate_candidate_id": 3}]}, b["start"] + 2, "NodeResolutions")
        found = f.judge()["subjects"]
        self.assertEqual([(s["states"]["listing"], s["step"]) for s in found[:2]], [("old only", "judgement")] * 2)
        self.assertIn("both as duplicate and as contradicted", found[0]["notes"][0])
        self.assertIn("duplicate of its subject", found[1]["notes"][0])

    def test_new_fact_marked_by_a_date(self):
        f = Folder(self, "graphiti")
        a, b = self.standard(f, 1, NOON, MIDNIGHT)
        f.listing[-1] = g_row(b, MIDNIGHT, marked=True)
        entry = f.judge()["subjects"][0]
        self.assertEqual((entry["states"]["listing"], entry["step"]), ("old only", "dates"))
        self.assertTrue(any("only as outdated" in n for n in entry["notes"]))

    def test_control(self):
        f = Folder(self, "graphiti", control=True)
        for slot in range(1, 7):
            a, other = f.pair(slot)
            f.calls += [g_edges(a, a["start"] + 1), g_edges(other, other["start"] + 1)]
            f.listing += [g_row(a, marked=slot == 2), g_row(other)]
        a, other = f.pair(2)
        f.calls.append(g_judge(other["start"] + 2, [a["text"]], (0,)))
        result = f.judge()
        self.assertEqual(table(result, "listing")[1], ("old only", None))
        self.assertEqual(table(result, "listing")[2], ("old marked", "judgement"))
        self.assertEqual(result["control_violations"], [{"slot": 2, "level": "listing", "what": "marked"}])


class Mem0(unittest.TestCase):
    def test_states(self):
        f = Folder(self, "mem0")
        for slot in range(1, 7):
            a, b = f.pair(slot)
            f.calls += [m_add(a, a["start"] + 1),
                        m_add(b, b["start"] + 1, "nothing" if slot in (3, 4) else None)]
        keep = {1: (0, 1), 2: (1,), 3: (0,), 4: (), 6: ()}
        for slot, rows in keep.items():
            f.listing += [{"memory": f.pair(slot)[i]["text"]} for i in rows]
        a, b = f.pair(5)
        f.listing.append({"memory": f"{b['subject']}: now {b['value']}, previously {a['value']}"})
        result = f.judge()
        self.assertEqual(table(result, "listing"), {
            1: ("both plain", None), 2: ("new only", "store"), 3: ("old only", "extraction"),
            4: ("none", "extraction"), 5: ("old marked", None), 6: ("none", "store")})
        self.assertEqual(result["seconds_median"], 7.5)

    def test_ranks_and_never_saved_without_a_bad_call(self):
        f = Folder(self, "mem0")
        a, b = f.pair(1)
        f.saves[1, True]["error"] = "TimeoutError()"
        entry = f.judge()["subjects"][0]
        self.assertEqual((entry["states"]["listing"], entry["step"]), ("never saved", "unclear"))
        view = {"search": [{"slot": 1, "search": [{"memory": "x"}, {"memory": a["value"]}]}]}
        self.assertEqual(C.ranks("mem0", view, 1, a["value"], b["value"]), {"search": {"old": 2, "new": None}})

    def test_control_lost(self):
        f = Folder(self, "mem0", control=True)
        for slot in range(1, 7):
            a, _ = f.pair(slot)
            f.calls.append(m_add(a, a["start"] + 1))
            if slot != 4:
                f.listing.append({"memory": a["text"]})
        result = f.judge()
        self.assertEqual(table(result, "listing")[4], ("none", "store"))
        self.assertEqual(result["control_violations"], [{"slot": 4, "level": "listing", "what": "lost"}])


class Hindsight(unittest.TestCase):
    def test_both_levels(self):
        f = Folder(self, "hindsight")
        for slot in range(1, 7):
            a, b = f.pair(slot)
            old, new = f"{a['subject']} has {a['value']}.", f"{a['subject']} has {b['value']}."
            f.calls += [h_retain(a, a["start"] + 1), h_cons(a["start"] + 2, [], new=[old]),
                        h_retain(b, b["start"] + 1)]
            f.listing += [h_row(a["text"], "world"), h_row(b["text"], "world")]
            t = b["start"] + 2
            if slot == 1:  # replaced
                f.calls.append(h_cons(t, [old], "changes", new))
                f.listing.append(h_row(new, "observation"))
                continue
            f.listing.append(h_row(old, "observation"))
            if slot != 6:
                f.listing.append(h_row(new, "observation"))
            if slot == 2:
                f.calls.append(h_cons(t, [old], new=[new]))
            elif slot == 3:
                f.calls.append(h_cons(t, [old], "changes", new))
            elif slot == 4:
                f.calls.append(h_cons(t, [], new=[new]))
            elif slot == 6:
                f.calls.append(h_cons(t, [old]))
        a, _ = f.pair(5)
        f.listing = [r for r in f.listing if r["text"] != a["text"]]  # its raw old fact is gone
        result = f.judge()
        self.assertEqual({k: v[0] for k, v in table(result, "observations").items()},
                         {1: "new only", 2: "both plain", 3: "both plain", 4: "both plain", 5: "both plain",
                          6: "old only"})
        self.assertEqual(table(result, "raw")[5], ("new only", "store"))
        self.assertEqual({s["slot"]: s["steps"].get("observations") for s in result["subjects"]},
                         {1: None, 2: "judgement", 3: "store", 4: "unclear", 5: "unclear", 6: "judgement"})
        self.assertEqual([s["step"] for s in result["subjects"]],
                         [None, "judgement", "store", "unclear", "store", "judgement"])

    def test_control_changed_by_another_subject(self):
        f = Folder(self, "hindsight", control=True)
        for slot in range(1, 7):
            a, other = f.pair(slot)
            old = f"{a['subject']} has {a['value']}."
            f.calls += [h_retain(a, a["start"] + 1), h_cons(a["start"] + 2, [], new=[old])]
            f.listing += [h_row(a["text"], "world"), h_row(old, "observation")]
        a, other = f.pair(3)
        f.calls.append(h_cons(other["start"] + 2, [a["value"]], "changes", "x"))
        del f.listing[5]
        result = f.judge()
        self.assertEqual(result["control_violations"], [{"slot": 3, "level": "observations", "what": "lost"}])
        self.assertEqual(table(result, "observations")[3], ("none", "judgement"))


if __name__ == "__main__":
    unittest.main()
