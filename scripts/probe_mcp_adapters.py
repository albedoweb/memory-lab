"""Run each MCP adapter by hand, without the harness, and print timings and raw answers.

    MEMLAB_SYSTEMS=... python3.12 scripts/probe_mcp_adapters.py [basic-memory|mcp-memory ...]
"""
import datetime
import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from memlab import adapters, limits  # noqa: E402
from memlab.facts import FactSource  # noqa: E402
from memlab.runner import lab_dir  # noqa: E402
from memlab.scan import scan  # noqa: E402

from memlab.adapters._mcp import descendants  # noqa: E402


def show(label, value):
    print(f"--- {label}: {value}", flush=True)


def timed(label, fn):
    started = time.monotonic()
    try:
        value = fn()
    except Exception as e:  # a probe: print and go on
        value = f"RAISED {type(e).__name__}: {e}"
    show(f"{label} [{time.monotonic() - started:.3f}s]", value)
    return value


def snapshot(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()[:8]
            for p in sorted(Path(root).rglob("*")) if p.is_file()}


def settle(system, client, label):
    before = snapshot(system.data)
    timed(f"settle {label}", lambda: client.settle(60))
    after = snapshot(system.data)
    show("files changed while settling", sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k)))


def look(system, client, facts, label):
    for i, fact in enumerate(facts):
        texts = timed(f"{label} search fact{i}", lambda: client.search(system.query_for(fact), 10, 60))
        hits = [n for n, t in enumerate(texts) if fact.token in t] if isinstance(texts, list) else None
        show("  results / ranks with the token", (len(texts) if hits is not None else None, hits))
        timed(f"{label} listing fact{i}", lambda: client.listing(fact.token, 60))


def probe(name):
    limits.wait_for_machine(Path.home())
    run = lab_dir().resolve() / "runs" / f"probe-{name}-{datetime.datetime.now():%Y%m%dT%H%M%S}"
    run.mkdir(parents=True)
    system = adapters.get(name)(run)
    timed("prepare", system.prepare)
    print(f"=== {name} {system.version()}  run folder {run}")
    if getattr(system, "resolved", None):
        show("dry run", system.resolved)
    source = FactSource(7)
    facts, new, never = source.many(5), source.one(), source.one()
    try:
        client = timed("start", lambda: system.open_client("a"))
        show("tools", sorted(client.tools))
        show("children", descendants(client.pid))
        acks = []
        for i, fact in enumerate(facts):
            ack = client.save(fact, 60)
            show(f"save fact{i} [{ack.seconds:.3f}s] ok={ack.ok} id={ack.id} error={ack.error}", "")
            if i == 0:
                show("RAW save answer", repr(ack.raw))
                timed("search at once", lambda: client.search(system.query_for(fact), 10, 60))
                timed("listing at once", lambda: client.listing(fact.token, 60))
            acks.append(ack)
        again = client.save(facts[0], 60)
        show(f"save fact0 again ok={again.ok}", repr(again.raw or again.error))
        settle(system, client, "after saves")
        show("children", descendants(client.pid))
        look(system, client, facts[:3], "saved")
        timed("search never", lambda: client.search(system.query_for(never), 3, 60))
        show("listing never", client.listing(never.token, 60))
        show("RAW first search result", client.search(system.query_for(facts[0]), 1, 60))

        ack = client.delete(acks[1], 60)
        show(f"delete fact1 [{ack.seconds:.3f}s] ok={ack.ok} error={ack.error}", repr(ack.raw))
        changed = type(facts[2])(facts[2].subject, facts[2].attribute, new.token)
        ack = client.change(acks[2], changed, 60)
        show(f"change fact2 [{ack.seconds:.3f}s] ok={ack.ok} error={ack.error}", repr(ack.raw))
        settle(system, client, "after delete and change")
        four = [facts[0], facts[1], facts[2], changed]
        look(system, client, four, "changed (0=kept, 1=deleted, 2=old, 3=new)")

        timed("graceful close", client.close)
        show("children seen at close", client.children)
        show("alive after close", system.procs.alive())
        system.procs.forget_dead()
        client = timed("reopen", lambda: system.open_client("b"))
        look(system, client, four, "after close")
        settle(system, client, "after reopen")

        ack = client.save(facts[3].__class__(never.subject, never.attribute, never.token), 60)
        show(f"save one more [{ack.seconds:.3f}s] ok={ack.ok}", ack.error)
        timed("kill -9 at once", client.kill)
        show("children seen at kill", client.children)
        show("files with its token after kill",
             [str(Path(p).relative_to(run)) for p in scan(system.data_paths(), [never.token])[never.token]])
        client = timed("reopen", lambda: system.open_client("c"))
        look(system, client, [never, facts[0]], "after kill, at once")
        settle(system, client, "after kill")
        look(system, client, [never], "after kill, settled")

        fact = source.one()
        client.begin_save(fact)
        timed("close with a save pending", client.close)
        ack = client.finish_save(30)
        show("its answer", ack and (ack.ok, ack.error))
        system.procs.forget_dead()

        show("files per token", {f"fact{i}": [str(Path(p).relative_to(run)) for p in paths]
                                 for i, paths in enumerate(scan(system.data_paths(),
                                                                [f.token for f in facts]).values())})
        stderr = sorted((run / "stderr").iterdir())
        show("stderr tail " + stderr[0].name, stderr[0].read_bytes()[-1500:].decode(errors="replace"))
    finally:
        leftovers = system.procs.kill_all()
        show("leftover process groups killed", leftovers)


if __name__ == "__main__":
    for name in sys.argv[1:] or ["mcp-memory", "basic-memory"]:
        probe(name)
