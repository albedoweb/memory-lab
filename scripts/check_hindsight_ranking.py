#!/usr/bin/env python3
"""Why does Hindsight place the right fact low at 1,000 facts? (test 7; docs/checks/hindsight-ranking.md)

One call = one server start on the data of --dir: `--build` first saves the facts of test 7 with --seed, then every
variant asks the same 100 questions as test 7 does. --server picks the server settings, --variants the recall request.
Uses the tester's adapter. Run through the run lock, with MEMLAB_SYSTEMS and MEMLAB_CACHE set.
"""
import argparse
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from memlab import adapters  # noqa: E402
from memlab.facts import FactSource  # noqa: E402
from memlab.scenarios import QUESTIONS  # noqa: E402

P = "HINDSIGHT_API_"
SERVERS = {  # on top of the adapter's settings (LLM none, reranker rrf)
    "rrf": {},
    "local": {P + "RERANKER_PROVIDER": "local"},
    "no-graph": {P + "ENABLE_GRAPH_RETRIEVAL": "false"},
    "no-text": {P + "ENABLE_TEXT_SEARCH": "false"},
    "no-graph-local": {P + "ENABLE_GRAPH_RETRIEVAL": "false", P + "RERANKER_PROVIDER": "local"},
    "rare-terms": {P + "TEXT_SEARCH_EXTENSION_NATIVE_MAX_TERM_DOC_FREQ": "0.1"},
    "boost-bm25": {P + "RECALL_STRATEGY_BOOSTS": "bm25:high"},
}
VARIANTS = {  # (fields of the recall request, question is the subject name alone)
    "default": ({}, False),
    "low": ({"budget": "low"}, False),
    "high": ({"budget": "high"}, False),
    "tokens32k": ({"max_tokens": 32768}, False),
    "subject": ({}, True),
    "trace": ({"trace": True}, False),
}


def place(rows, token):
    return next((n for n, row in enumerate(rows, 1) if token in row["text"]), None)


def arms_of(trace, token):
    """Per search arm: place of the right fact (None: not in the arm) and the number of candidates."""
    found = {}
    for arm in trace["retrieval_results"]:
        if not arm["results"]:
            continue
        name = f"{arm['method_name']}/{arm.get('fact_type')}"
        texts = [(r["text"], r) for r in arm["results"]]
        hit = next(((n, r) for n, (text, r) in enumerate(texts, 1) if token in text), None)
        found[name] = {"n": len(texts), "place": hit[0] if hit else None,
                       "score": hit[1].get("score") if hit else None,
                       "top_score": arm["results"][0].get("score")}
    return found


def fusion_of(trace, token):
    """The fused list: how many facts stand above the right one, how many of them are in three or more arms."""
    merged = trace["rrf_merged"]
    arms = [sum(k.endswith("_rank") and k != "final_rrf_rank" for k in row["source_ranks"]) if "source_ranks" in row
            else sum(k in row for k in ("semantic_rank", "bm25_rank", "graph_rank", "temporal_rank")) for row in merged]
    mine = next((n for n, row in enumerate(merged) if token in row["text"]), None)
    return {"above": mine, "above_in_3_arms": None if mine is None else sum(a >= 3 for a in arms[:mine]),
            "all_in_3_arms": sum(a >= 3 for a in arms)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--seed", type=int, default=101)
    ap.add_argument("--facts", type=int, default=1000)
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--part", default="0:", help="with --build: save only facts[a:b], to keep one call short")
    ap.add_argument("--server", default="rrf", choices=SERVERS)
    ap.add_argument("--variants", default="default")
    ap.add_argument("--limit", type=int, default=QUESTIONS)
    a = ap.parse_args()

    run = Path(a.dir).resolve()
    run.mkdir(parents=True, exist_ok=True)
    source = FactSource(a.seed)
    facts = source.many(a.facts)
    source.one()  # test 7 takes its "never saved" fact here
    sample = random.Random(a.seed).sample(facts, min(QUESTIONS, a.facts))[:a.limit]

    system = adapters.get("hindsight")(run)
    ports_file = run / "ports.json"
    if ports_file.exists():  # pg0 keeps its instance by port: later calls use the ports of the build
        ports = json.loads(ports_file.read_text())
        system._free_ports = lambda n: ports
        system.bank_made = True
    system.prepare()
    ports_file.write_text(json.dumps([system.api_port, system.pg_port]))
    system.env.update(SERVERS[a.server])
    client = system.open_client("a")
    try:
        if a.build:
            t0 = time.monotonic()
            first, last = (int(x) if x else None for x in a.part.split(":"))
            part = facts[first:last]
            for fact in part:
                ack = client.save(fact, 60)
                if not ack.ok:
                    raise SystemExit(f"save failed: {ack.error}")
            client.settle(120)
            print(f"saved {len(part)} facts in {time.monotonic() - t0:.0f} s", flush=True)
        for variant in a.variants.split(","):
            extra, subject_only = VARIANTS[variant]
            rows, t0 = [], time.monotonic()
            for fact in sample:
                body = {"query": fact.subject if subject_only else fact.question, **extra}
                answer = system.http("POST", "/v1/default/banks/memlab/memories/recall", body, 120)
                got = answer["results"]
                row = {"subject": fact.subject, "attribute": fact.attribute, "rank": place(got, fact.token),
                       "results": len(got), "scores_of_first": [r.get("scores") for r in got[:3]]}
                if extra.get("trace"):
                    trace = answer["trace"]
                    row["arms"] = arms_of(trace, fact.token)
                    row["fusion"] = fusion_of(trace, fact.token)
                    row["temporal"] = trace.get("query", {}).get("temporal_constraint")
                    if fact is sample[0]:
                        (run / f"trace-{a.server}.json").write_text(json.dumps(answer, indent=1))
                rows.append(row)
            ranks = [r["rank"] for r in rows]
            out = {"seed": a.seed, "facts": a.facts, "server": a.server, "variant": variant, "questions": len(rows),
                   **{f"top{k}": sum(r is not None and r <= k for r in ranks) for k in (1, 5, 10)},
                   "anywhere": sum(r is not None for r in ranks),
                   "results_min": min(r["results"] for r in rows), "results_max": max(r["results"] for r in rows),
                   "seconds_per_question": round((time.monotonic() - t0) / len(rows), 3)}
            print(json.dumps(out), flush=True)
            with open(run / "summary.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(out) + "\n")
            (run / f"rows-{a.server}-{variant}.json").write_text(json.dumps(rows, indent=1))
    finally:
        client.close(60)
        system.remove_segments()


if __name__ == "__main__":
    main()
