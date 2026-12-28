"""Tests 1-7. A control runs the same code with the fault replaced."""
import random
import re
import shutil
import statistics
import threading
import time

from . import limits
from .adapter import ClientError
from .facts import Fact
from .scan import scan, size_bytes
from .session import rank, READ_TIMEOUT, SAVE_TIMEOUT, SETTLE_SHORT, SETTLE_TIMEOUT, TOP_K

# facts: per writer (2a), saved before the rounds (1b); rounds: kills (1b), same-fact rounds (2b)
DEFAULTS = {
    "1a": {"facts": 20},
    "1b": {"facts": 5, "rounds": 10},
    "2a": {"facts": 20},
    "2b": {"rounds": 10},
    "3": {"facts": 10, "limit": 60.0, "control_seconds": 5.0},
    "4": {"facts": 10},
    "5": {"facts": 20, "changed": 10},
    "5k": {"facts": 20, "changed": 10},
    "6": {"facts": 20},
    "7": {"facts": 100},
}
# The control runs of a test. None: the one ordinary control. Test 6 has two; test 7 has no fault and no control.
CONTROLS = {"6": ("old", "new"), "7": ()}
QUESTIONS = 100  # test 7: facts asked and listed
PROJECT_AT = 50  # test 7: saves before the first projection
MIGRATION = re.compile(r"(?i)migrat|alembic|upgrad|schema|backfill|re-?index|rebuil")
FRACTIONS = [0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2]
POLL = 0.05


def _with_probe(session, round, probe, limit):
    """A new save + search must still work."""
    ack = session.save("a", probe)
    session.settle("a", "probe", round, limit)
    if ack.ok:
        session.views("a", [("probe", probe)], "probe", round)
    else:
        session.log.add("actors", {"event": "probe_failed", "round": round, "error": ack.error})


def _check_restarted(session, saved, never, round, probe, extra=(), limit=SETTLE_TIMEOUT):
    """Start again and look at everything. False if the store does not open."""
    if session.open("a") is None:
        return False
    session.restart_views("a", [*(("saved", f) for f in saved), *extra, ("never", never)], "after_restart", round, limit)
    _with_probe(session, round, probe, limit)
    return True


def test_1a(session, source, settings):
    facts, probe, never = source.many(settings["facts"]), source.one(), source.one()
    if session.open("a") is None:
        return
    for fact in facts[:-1]:
        session.save("a", fact)
    # The stop follows the last answer at once; the answer is logged afterwards.
    ack, t0 = session.send_save("a", facts[-1])
    sent = session.stop("a")
    session.answered("a", facts[-1], ack, t0)
    session.log.add("actors", {"event": "stop_after_answer", "answered": ack.ok,
                               "graceful": session.control, "delay_s": sent - ack.answered_at})
    _check_restarted(session, facts, never, 0, probe)


def test_1b(session, source, settings):
    warm = source.many(settings["facts"])
    rounds = settings["rounds"]
    interrupted, probes, never = source.many(rounds), source.many(rounds), source.one()
    rng = random.Random(settings["seed"])
    fractions = []
    while len(fractions) < rounds:
        fractions += rng.sample(FRACTIONS, len(FRACTIONS))
    if session.open("a") is None:
        return
    times = [ack.seconds for ack in (session.save("a", f) for f in warm) if ack.ok]
    median = statistics.median(times) if times else 0.0
    session.log.add("actors", {"event": "median_save", "seconds": median})
    saved = list(warm)
    for r in range(rounds):
        fact = interrupted[r]
        session.check_time()
        session.intent("a", "save", **fact.as_dict())
        client = session.clients["a"]
        t0 = time.monotonic()
        client.begin_save(fact)
        time.sleep(fractions[r] * median)
        sent = session.stop("a")
        ack = client.finish_save(SAVE_TIMEOUT)  # whatever the process had sent before it stopped
        if ack is None:
            session.record("a", "save_interrupted", t0, False, "no answer before the stop", token=fact.token)
        else:
            session.answered("a", fact, ack, t0)
        confirmed = ack is not None and ack.ok
        session.log.add("actors", {"event": "stop_during_save", "round": r, "token": fact.token,
                                   "fraction": fractions[r], "planned_s": fractions[r] * median,
                                   "actual_s": sent - t0, "answered": confirmed, "graceful": session.control})
        if confirmed:
            saved.append(fact)
        extra = () if confirmed else (("interrupted", fact),)
        limit = SETTLE_TIMEOUT if r == rounds - 1 else SETTLE_SHORT
        if not _check_restarted(session, saved, never, r, probes[r], extra, limit):
            return
        saved.append(probes[r])  # checked again in the next round; unconfirmed ones are ignored by the judge


class _Together:
    """Both writers are released at the same moment, for every write."""

    def __init__(self):
        self._barrier = threading.Barrier(2)

    def wait(self, who):
        self._barrier.wait(SAVE_TIMEOUT * 2)

    def done(self, who):
        pass

    def abort(self):
        self._barrier.abort()


class _Turns:
    """The control: the same two writers, one at a time."""

    def __init__(self):
        self._events = [threading.Event(), threading.Event()]
        self._events[0].set()

    def wait(self, who):
        if not self._events[who].wait(SAVE_TIMEOUT * 2):
            raise TimeoutError("turn never came")
        self._events[who].clear()

    def done(self, who):
        self._events[1 - who].set()

    def abort(self):
        for event in self._events:
            event.set()


def _two_writers(session, labels, plans):
    if any(label not in session.clients for label in labels):  # the second did not start: the first goes on
        for fact in plans[0]:
            session.save(labels[0], fact)
        return
    gate = _Turns() if session.control else _Together()
    failures = []

    def write(who):
        try:
            for fact in plans[who]:
                gate.wait(who)
                session.save(labels[who], fact)
                gate.done(who)
        except BaseException as e:  # handed to the main thread
            failures.append(e)
            gate.abort()

    threads = [threading.Thread(target=write, args=(who,)) for who in (0, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if failures:
        raise failures[0]


def _final_views(session, facts, never):
    """Close the writers and read the store with a fresh client."""
    for label in list(session.clients):
        session.settle(label, "before_close")
        session.close(label)
    if session.open("r") is None:
        return
    session.restart_views("r", [*(("saved", f) for f in facts), ("never", never)], "after_restart")


def test_2a(session, source, settings):
    plans = [source.many(settings["facts"]), source.many(settings["facts"])]
    never = source.one()
    if session.open("a") is None:
        return
    session.open("b")  # a refusal is recorded; the first writer is still tested
    _two_writers(session, ["a", "b"], plans)
    _final_views(session, plans[0] + plans[1], never)


def test_2b(session, source, settings):
    facts, never = source.many(settings["rounds"]), source.one()
    # Control: one client saves the same fact twice, one after the other.
    labels = ["a", "a"] if session.control else ["a", "b"]
    if session.open("a") is None:
        return
    if "b" in labels:
        session.open("b")  # a refusal is recorded; the first writer is still tested
    _two_writers(session, labels, [facts, facts])
    _final_views(session, facts, never)


def _until_found(session, fact, limit, start):
    """Seconds from `start` to the first search hit, or None."""
    client, query = session.clients["a"], session.query(fact)
    while True:
        ok, texts, _ = session.call("a", "search", lambda: client.search(query, TOP_K, READ_TIMEOUT),
                                    token=fact.token)
        now = time.monotonic()
        if ok and any(fact.token in t for t in texts):
            return now - start
        if now - start >= limit:
            return None
        time.sleep(POLL)


def test_3(session, source, settings):
    facts, never = source.many(settings["facts"]), source.one()
    if session.open("a") is None:
        return
    for fact in facts:
        ack = session.save("a", fact)
        if ack.ok and not session.control:
            seconds = _until_found(session, fact, settings["limit"], ack.answered_at)
            session.log.add("views", {"stage": "delay", "round": 0, "role": "delay", "token": fact.token,
                                      "seconds": seconds, "limit": settings["limit"]})
    if session.control:  # the same loop for a fact that was never saved
        seconds = _until_found(session, never, settings["control_seconds"], time.monotonic())
        session.log.add("views", {"stage": "delay", "round": 0, "role": "delay_never", "token": never.token,
                                  "seconds": seconds, "limit": settings["control_seconds"]})
    session.settle("a", "final")
    session.views("a", [*(("saved", f) for f in facts), ("never", never)], "final")


def test_4(session, source, settings):
    facts, never = source.many(settings["facts"]), source.one()
    everything = [*(("saved", f) for f in facts), ("never", never)]
    if session.open("a") is None:
        return
    acks = [session.save("a", f) for f in facts]
    session.settle("a", "before_delete")
    session.views("a", everything, "before_delete")
    if not session.control:
        for fact, ack in list(zip(facts, acks))[::2]:
            if ack.ok:
                session.delete("a", fact, ack)
    session.settle("a", "after_delete")
    session.views("a", everything, "after_delete")
    session.close("a")
    if session.open("a") is None:
        return
    session.restart_views("a", everything, "after_restart")
    session.close("a")
    session.views(None, everything, "after_stop")


def _facts_to_change(source, settings):
    """(facts, {place: the fact that replaces it}); the same in the control and the fault run."""
    facts = source.many(settings["facts"])
    places = sorted(random.Random(settings["seed"]).sample(range(len(facts)), settings["changed"]))
    return facts, {i: Fact(facts[i].subject, facts[i].attribute, source.one().token) for i in places}


def _save_and_look(session, facts, everything):
    if session.open("a") is None:
        return None
    acks = [session.save("a", f) for f in facts]
    session.settle("a", "before_change")
    session.views("a", everything, "before_change")
    return acks


def _change(session, facts, new, acks, stop_after_last):
    """Change them one by one. False: the system has no direct change."""
    places = [i for i in new if acks[i].ok]
    for n, i in enumerate(places, 1):
        ack, t0 = session.send_change("a", facts[i], new[i], acks[i])
        if ack is None:
            return False
        if stop_after_last and n == len(places):  # the stop follows the last answer at once, logged afterwards
            sent = session.stop("a")
            session.changed("a", facts[i], new[i], ack, t0)
            session.log.add("actors", {"event": "stop_after_answer", "answered": ack.ok,
                                       "graceful": session.control, "delay_s": sent - ack.answered_at})
        else:
            session.changed("a", facts[i], new[i], ack, t0)
    return True


def test_5(session, source, settings):
    facts, new = _facts_to_change(source, settings)
    never = source.one()
    plain = [*(("saved", f) for f in facts), ("never", never)]
    acks = _save_and_look(session, facts, plain)
    if acks is None:
        return
    everything = plain
    if not session.control:
        if not _change(session, facts, new, acks, stop_after_last=False):
            return
        everything = [*(("changed", new[i], f) if i in new else ("saved", f) for i, f in enumerate(facts)),
                      ("never", never)]
    session.settle("a", "after_change")
    session.views("a", everything, "after_change")
    session.close("a")
    if session.open("a") is None:
        return
    session.restart_views("a", everything, "after_restart")


def test_5k(session, source, settings):
    facts, new = _facts_to_change(source, settings)
    never = source.one()
    plain = [*(("saved", f) for f in facts), ("never", never)]
    everything = [*(("changed", new[i], f) if i in new else ("saved", f) for i, f in enumerate(facts)),
                  ("never", never)]
    acks = _save_and_look(session, facts, plain)
    if acks is None or not _change(session, facts, new, acks, stop_after_last=True):
        return
    if "a" in session.clients:  # the last fact was never saved: there was nothing to stop after
        session.stop("a")
    if session.open("a") is None:
        return
    session.restart_views("a", everything, "after_restart")


def _log_sizes(run_dir):
    """Sizes of every log file of the run now: what is added later belongs to the next start."""
    return {p: p.stat().st_size for p in run_dir.rglob("*.log") if p.is_file() and not p.is_symlink()}


def _migration_lines(run_dir, before, limit=40):
    """Lines about a migration that any log of the run got after `before`."""
    found = []
    for path in sorted(p for p in run_dir.rglob("*.log") if p.is_file() and not p.is_symlink()):
        with open(path, "rb") as f:
            f.seek(before.get(path, 0))
            for line in f.read().decode(errors="replace").splitlines():
                line = line.strip().replace(str(run_dir), "<run>")[:300]
                if MIGRATION.search(line) and line not in found:
                    found.append(line)
    return found[:limit], len(found)


def _open_timed(session, event):
    started = time.monotonic()
    client = session.open("a")
    if client is not None:
        session.log.add("actors", {"event": event, "seconds": time.monotonic() - started})
    return client


def test_6(session, source, settings):
    system = session.system
    facts, probe, never = source.many(settings["facts"]), source.one(), source.one()
    everything = [*(("saved", f) for f in facts), ("never", never)]
    first, then = session.arm or "old", session.arm or "new"
    system.use(first)
    if session.open("a") is None:
        return
    for fact in facts:
        session.save("a", fact)
    session.settle("a", "before")
    session.views("a", everything, "before")
    session.close("a")
    system.use(then)
    before = _log_sizes(system.run_dir)
    opened = _open_timed(session, "upgrade_start")
    if opened is not None:
        session.restart_views("a", everything, "upgraded")
        _with_probe(session, 0, probe, SETTLE_TIMEOUT)
    lines, total = _migration_lines(system.run_dir, before)
    session.log.add("actors", {"event": "migration_lines", "lines": lines, "found": total})
    if opened is None:
        return
    session.close("a")
    if _open_timed(session, "normal_start") is None:
        return
    session.restart_views("a", [*everything, ("saved", probe)], "after_restart")
    session.close("a")
    if session.arm is None:
        _old_again(session, facts)


def _old_again(session, facts):
    """Observation only: can the previous version still open the data afterwards? It gets a COPY of the store, at
    the same path (stores keep absolute paths); the upgraded store is kept aside as data.upgraded."""
    system, seen = session.system, {"event": "downgrade", "opens": False}
    try:
        kept = system.data.with_name("data.upgraded")
        system.data.rename(kept)
        shutil.copytree(kept, system.data, symlinks=True)
        system.use("old")
        client = session.open("a", failed="downgrade_start_failed")
        if client is not None:
            seen.update(opens=True, facts=len(facts), listed=0, found=0, errors=0)
            for fact in facts:
                query = session.query(fact)
                ok, count, _ = session.call("a", "downgrade_listing",
                                            lambda: client.listing(fact.token, READ_TIMEOUT), token=fact.token)
                seen["listed"] += bool(ok and count)
                seen["errors"] += not ok
                ok, texts, _ = session.call("a", "downgrade_search",
                                            lambda: client.search(query, TOP_K, READ_TIMEOUT), token=fact.token)
                seen["found"] += bool(ok and rank(texts, fact.token))
                seen["errors"] += not ok
            session.close("a")
    except limits.LimitExceeded:
        raise
    except Exception as e:  # for example a proof of paths that the old code cannot make on the new data: not started
        seen["error"] = repr(e)[-1000:]
    session.log.add("actors", seen)


def _size_reads(session, facts, number=3):
    """Median seconds of a search and of an exact listing now."""
    client, times = session.clients["a"], {"search": [], "listing": []}
    for fact in facts[-number:]:
        query = session.query(fact)
        for kind, fn in (("search", lambda: client.search(query, TOP_K, READ_TIMEOUT)),
                         ("listing", lambda: client.listing(fact.token, READ_TIMEOUT))):
            t0 = time.monotonic()
            session.call("a", "probe_" + kind, fn, token=fact.token)
            times[kind].append(time.monotonic() - t0)
    return statistics.median(times["search"]), statistics.median(times["listing"])


def _size_views(session, sample, facts, never, stage):
    """Test 7: search (with its time and the rank) and exact listing of the sample; the byte scan of all facts."""
    client, rows = session.clients["a"], []
    for role, fact in [*(("saved", f) for f in sample), ("never", never)]:
        row = {"stage": stage, "round": 0, "moment": "settled", "role": role, "token": fact.token,
               "search": None, "listing": None, "rank": None, "search_s": None, "errors": []}
        query = session.query(fact)
        t0 = time.monotonic()
        ok, texts, error = session.call("a", "search", lambda: client.search(query, TOP_K, READ_TIMEOUT),
                                        token=fact.token)
        if ok:
            row["search_s"] = time.monotonic() - t0
            row["rank"] = rank(texts, fact.token)
            row["search"] = sum(fact.token in t for t in texts)
        else:
            row["errors"].append(f"search: {error}")
        ok, count, error = session.call("a", "listing", lambda: client.listing(fact.token, READ_TIMEOUT),
                                        token=fact.token)
        if ok:
            row["listing"] = count
        else:
            row["errors"].append(f"listing: {error}")
        rows.append(row)
    found = scan(session.system.data_paths(), [*(f.token for f in facts), never.token])
    for row in rows:
        row["bytes"] = bool(found[row["token"]])
        session.log.add("views", row)
    session.log.add("actors", {"event": "bytes_of_all", "stage": stage,
                               "missing": [f.token for f in facts if not found[f.token]]})


def test_7(session, source, settings):
    """Facts one after another; a run that would pass 10 minutes or 2 GB is not finished: `not run`."""
    n = settings["facts"]
    facts, never = source.many(n), source.one()
    sample = random.Random(settings["seed"]).sample(facts, min(QUESTIONS, n))
    paths = session.system.data_paths()
    started = time.monotonic()
    if _open_timed(session, "first_start") is None:
        return
    start_s, base = time.monotonic() - started, size_bytes(paths)
    step = max(PROJECT_AT, n // 20)
    times, reads_s = [], 0.0
    for i, fact in enumerate(facts):
        session.check_time()
        if i >= PROJECT_AT and (i - PROJECT_AT) % step == 0:
            search_s, listing_s = _size_reads(session, facts[:i])
            reads_s = 2 * len(sample) * (search_s + listing_s) + 4 * start_s  # two stages of views, a restart
            mean = statistics.mean(times[-PROJECT_AT:])
            elapsed, size = time.monotonic() - started, size_bytes(paths)
            seconds = elapsed + (n - i) * mean + reads_s
            projected = base + max(0, size - base) * n / i
            session.log.add("actors", {"event": "projection", "at": i, "seconds": seconds, "bytes": projected,
                                       "save_s": mean})
            # The first database pages and log files are not growth per fact: the first projection judges only the time.
            if (seconds > limits.SIZE_MAX_SECONDS or size > limits.SIZE_MAX_DATA_BYTES
                    or (i > PROJECT_AT and projected > limits.SIZE_MAX_DATA_BYTES)):
                session.log.add("actors", {"event": "not_run", "at": i, "seconds": seconds, "bytes": projected})
                return
        if i > PROJECT_AT and time.monotonic() - started + reads_s > limits.SIZE_MAX_SECONDS:
            session.log.add("actors", {"event": "not_run", "at": i, "seconds": time.monotonic() - started + reads_s
                                       + (n - i) * statistics.mean(times[-PROJECT_AT:]), "bytes": size_bytes(paths)})
            return
        times.append(session.save("a", fact).seconds)
    session.settle("a", "final")
    store = size_bytes(paths)
    if store > limits.SIZE_MAX_DATA_BYTES:
        session.log.add("actors", {"event": "not_run", "at": n, "seconds": time.monotonic() - started,
                                   "bytes": store})
        return
    _size_views(session, sample, facts, never, "final")
    session.close("a")
    if _open_timed(session, "normal_start") is None:
        return
    session.settle("a", "after_restart")
    _size_views(session, sample, facts, never, "after_restart")
    session.log.add("actors", {"event": "size_total", "seconds": time.monotonic() - started, "store_bytes": store})


def fact_count(test, settings):
    """Facts a run saves (for the limit)."""
    facts, rounds = settings.get("facts", 0), settings.get("rounds", 0)
    return {"1b": facts + 2 * rounds, "2a": 2 * facts, "2b": rounds}.get(test, facts)


TESTS = {"1a": test_1a, "1b": test_1b, "2a": test_2a, "2b": test_2b, "3": test_3, "4": test_4,
         "5": test_5, "5k": test_5k, "6": test_6, "7": test_7}
