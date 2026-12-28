"""Pure functions: from the logs and views of a run folder to a verdict."""
import statistics

HELD, FAILED, NO_CONTROL, HARNESS_ERROR = "held", "failed", "no control", "harness error"
ONE_PROCESS = "one process only"
NO_CHANGE, NOT_RUN = "no direct change", "not run"
# Test 5: what is there after a change, and the violation word for everything but the new fact alone.
STATES = {(True, False): "new only", (True, True): "both", (False, True): "old only", (False, False): "none"}
STATE_WORDS = {"both": "old fact still listed beside the new", "old only": "only the old fact listed",
               "none": "neither old nor new listed"}
TWO_WRITERS = ("2a", "2b")
# Errors of these operations are never violations: each is its own observation (docs/RULES.md).
APART = ("settle", "search_meaning", "downgrade_listing", "downgrade_search")

STAGES = {"1a": {"after_restart"}, "1b": {"after_restart"}, "2a": {"after_restart"}, "2b": {"after_restart"},
          "3": {"final"}, "4": {"before_delete", "after_delete", "after_restart", "after_stop"},
          "5": {"before_change", "after_change", "after_restart"}, "5k": {"before_change", "after_restart"},
          "6": {"before", "upgraded", "after_restart"}}


class _Result:
    def __init__(self):
        self.violations, self.observations, self.copies = [], [], {}
        self.found = []  # [stage, round, token] the search returned: what verdict() compares a fault run with
        self.harness_error = None
        self.meaning_found, self.meaning_missed = [], []  # [stage, round, token] of search by meaning
        self.unfinished = 0  # settles that did not finish
        self.refused = None  # 2a, 2b: the error with which the second process was refused
        self.extra = {}  # tests 5-7: what their tables show
        self.facts = {"confirmed_facts": 0, "save_median_s": None, "empty_files": None}

    def violate(self, what, **info):
        self.violations.append({"what": what, **info})

    def note(self, what, **info):
        self.observations.append({"what": what, **info})

    def broken(self, why):
        self.harness_error = self.harness_error or why

    def as_dict(self):
        return {"violations": self.violations, "observations": self.observations,
                "copies": self.copies, "found": self.found, "meaning_found": self.meaning_found,
                "meaning_missed": self.meaning_missed, "background_unfinished": self.unfinished,
                "refused": self.refused, **self.facts, **self.extra, "harness_error": self.harness_error}


def judge(run, confirmed, ops, actors, views):
    """What one run shows by itself (run = run.json)."""
    result = _Result()
    test, control = run["test"], run["control"]
    for row in actors:
        if row["event"] == "harness_error":
            result.broken(row["error"])
    checked = [a for a in actors if a["event"] == "processes_checked"]
    if not checked:
        result.broken("the run did not finish")
    elif checked[-1]["alive"]:
        result.broken(f"processes still alive: {checked[-1]['alive']}")

    result.refused = _refusal(test, ops, actors)
    did_not_start = second_missing = False
    for row in actors:
        if row["event"] == "start_failed":
            if test in TWO_WRITERS and row["client"] == "b":  # the first writer goes on: views are taken
                second_missing = True
            else:
                did_not_start = True
            extra = {"refusal": True} if result.refused and row["client"] == "b" else {}
            result.violate("store did not open", client=row["client"], error=row["error"], **extra)
        elif row["event"] == "probe_failed":
            result.violate("new save after restart failed", round=row["round"], error=row["error"])
        elif row["event"] == "left_after_close":
            result.note("processes left after a graceful stop", pid=row["pid"])

        elif row["event"] == "empty_files":
            result.facts["empty_files"] = len(row["files"])
            if row["files"]:
                result.note("empty files", count=len(row["files"]), files=row["files"])

    if any(a["event"] == "no_direct_change" for a in actors):
        result.extra["no_change"] = True
    for row in actors:
        if row["event"] == "not_run":
            result.extra["not_run"] = {k: row[k] for k in ("at", "seconds", "bytes")}

    _judge_errors(result, test, control, ops)
    _judge_unfinished(result, ops)
    seconds = [o["seconds"] for o in ops if o["kind"] == "save" and o["ok"]]
    if seconds:
        result.facts["save_median_s"] = statistics.median(seconds)
    saved = {c["token"]: c["t"] for c in confirmed if c["kind"] == "save"}
    deleted = {c["token"]: c["t"] for c in confirmed if c["kind"] == "delete"}
    # A delete that answered with an error leaves the fact's state unknown.
    result.facts["confirmed_facts"] = len(saved)
    unsure = {o["token"] for o in ops if o["kind"] == "delete" and not o["ok"]}
    changed = {c["old_token"]: c["t"] for c in confirmed if c["kind"] == "change"}
    if test == "7":
        _judge_size(result, run, saved, ops, actors, views, did_not_start)
        return result.as_dict()
    settled = [v for v in views if v.get("moment") != "at_once"]
    _judge_views(result, test, control, saved, deleted, unsure, settled, changed)
    _judge_at_once(result, saved, deleted, settled, [v for v in views if v.get("moment") == "at_once"])
    if test == "5" or test == "5k":
        _summary_of_change(result, settled)
    if test == "6":
        _summary_of_upgrade(result, actors)
    if not did_not_start and not result.extra.get("no_change"):
        _judge_complete(result, run, saved, settled)
        early = {(v["stage"], v["round"]) for v in views if v.get("moment") == "at_once"}
        late = {(v["stage"], v["round"]) for v in settled if v["stage"] == "after_restart"}
        if late - early:
            result.broken(f"no at_once views after a restart: {sorted(late - early)}")
        if not saved:
            result.violate("no save was confirmed")
        if test == "4" and not control and not deleted:
            result.violate("no delete was confirmed")
    if test == "3":
        _judge_delay(result, views)
    if test in TWO_WRITERS and not did_not_start and not second_missing:
        _judge_overlap(result, control, ops)
    _judge_actors(result, actors)
    return result.as_dict()


def _judge_errors(result, test, control, ops):
    """Errors are never lost: unclean in a control, listed as observations under a fault."""
    failed = [o for o in ops if not o["ok"] and o["kind"] not in ("save_interrupted", *APART)]
    for row in failed:
        info = {"kind": row["kind"], "client": row["client"], "token": row.get("token"), "error": row["error"]}
        # In 2b a refusal of the second copy is a legitimate answer in both runs.
        if control and not (test == "2b" and row["kind"] == "save"):
            if result.refused and row["client"] == "b" and row["kind"] == "save":
                info["refusal"] = True
            result.violate("error in the control", **info)
        else:
            result.note("error", **info)


def _judge_unfinished(result, ops):
    for row in ops:
        if row["kind"] == "settle" and not row["ok"]:
            result.unfinished += 1
            result.note("background work not finished", client=row["client"], stage=row.get("stage"),
                        round=row.get("round"), seconds=round(row.get("seconds", 0.0), 1), error=row["error"])


def _refusal(test, ops, actors):
    """2a and 2b: the error if the second process was refused (at its start, or at each of its saves) while
    the first one worked. A timeout is not a refusal."""
    failed_starts = {a["client"]: a["error"] for a in actors if a["event"] == "start_failed"}
    if test not in TWO_WRITERS or "a" in failed_starts:
        return None
    saves = [o for o in ops if o["kind"] == "save"]
    first = [o for o in saves if o["client"] == "a"]
    done = {o.get("token") for o in first if o["ok"]}
    # 2b: "a" may be refused a second copy of a fact it has saved.
    if not first or not all(o["ok"] or (test == "2b" and o.get("token") in done) for o in first):
        return None
    if "b" in failed_starts:
        errors = [failed_starts["b"]]
    else:
        second = [o for o in saves if o["client"] == "b"]
        errors = [] if any(o["ok"] for o in second) else [o["error"] for o in second]
    if not errors or any(e.startswith("timeout") for e in errors):
        return None
    return errors[0]


def _judge_views(result, test, control, saved, deleted, unsure, views, changed=()):
    for row in views:
        role = row["role"]
        if role.startswith("delay"):
            continue
        token, where = row["token"], {"token": row["token"], "stage": row["stage"], "round": row["round"]}
        if role == "never":
            if row["search"] or row["listing"] or row["bytes"]:
                result.broken(f"a fact that was never saved was found ({row['stage']})")
            elif row["errors"]:
                result.violate("view error", errors=row["errors"], **where)
            continue
        for error in row["errors"]:
            result.violate("view error", errors=[error], **where)
        if role == "changed":
            _judge_changed(result, changed, row, where)
            continue
        if role == "interrupted":
            _judge_interrupted(result, row, where)
            continue
        if token not in saved or saved[token] > row["t"]:
            if row["listing"] or row["search"]:
                result.note("a save that was not confirmed is there", **where)
            continue
        if test == "2b" and row["listing"] is not None:
            result.copies[token] = row["listing"]
        if token in deleted and deleted[token] <= row["t"]:
            for view in ("search", "listing"):
                if row[view]:
                    result.violate("deleted fact returned", view=view, **where)
            if row["bytes"]:
                result.note("bytes left after a delete", files=row["bytes"], **where)
            continue
        if token in unsure:
            continue
        if row.get("meaning_error"):
            result.note("search by meaning error", error=row["meaning_error"], **where)
        elif row.get("meaning") is not None:
            (result.meaning_found if row["meaning"] else result.meaning_missed).append(
                [row["stage"], row["round"], token])
        lost = [view for view in row["taken"]
                if view == "bytes" and not row["bytes"] or view == "listing" and row["listing"] == 0]
        for view in lost:
            result.violate("confirmed fact lost", view=view, **where)
        if row["search"]:
            result.found.append([row["stage"], row["round"], token])
        # In test 3 the search is the measurement itself (delay rows).
        elif row["search"] == 0 and not lost and test != "3":
            if control:
                result.note("not findable in the control", **where)
            else:  # verdict() keeps it only if the control found this fact at this stage
                result.violate("not findable", **where)
        if row["stage"] == "after_restart" and not row.get("in_truth", True):
            result.note("confirmed fact not in the place of truth", **where)
        if row["listing"] is not None and row["listing"] > 1:
            if test == "2b":
                result.note("copies of a fact saved twice", copies=row["listing"], **where)
            else:
                result.violate("duplicate", view="listing", copies=row["listing"], **where)
        elif test != "2b" and row["search"] is not None and row["search"] > 1:
            result.note("search returns a fact more than once", hits=row["search"], **where)


def _judge_changed(result, changed, row, where):
    """A fact that was changed: search, listing and bytes of the row are those of the new token."""
    token = row["token"]
    if token not in changed or changed[token] > row["t"]:
        if row["listing"] or row["search"]:
            result.note("a change that was not confirmed is there", **where)
        return
    if row["listing"] is None or row["search"] is None or row["old_listing"] is None:
        return  # already a view error
    listing = STATES[row["listing"] > 0, row["old_listing"] > 0]
    search = STATES[row["search"] > 0, row["old_search"] > 0]
    result.note("changed fact", listing=listing, search=search, rank=row["rank"], old_rank=row["old_rank"],
                old_bytes=row["old_bytes"], **where)
    if row["search"]:
        result.found.append([row["stage"], row["round"], token])
    if listing != "new only":
        result.violate(STATE_WORDS[listing], **where)
    if row["listing"] > 1:
        result.violate("duplicate", view="listing", copies=row["listing"], **where)
    if not row["bytes"]:
        result.violate("confirmed fact lost", view="bytes", **where)
    if not row["search"] and row["listing"]:  # verdict() keeps it only if the control found the fact here
        result.violate("not findable", **where)


def _summary_of_change(result, views):
    """Over the changed facts after the restart: how many are in each state, by listing and by search."""
    notes = [o for o in result.observations if o["what"] == "changed fact" and o["stage"] == "after_restart"]
    if not notes:
        return
    count = {view: {s: sum(o[view] == s for o in notes) for s in STATES.values()} for view in ("listing", "search")}
    result.extra["change"] = {
        "changed": len(notes), **{view: {s: n for s, n in found.items() if n} for view, found in count.items()},
        "old_bytes_left": sum(bool(o["old_bytes"]) for o in notes),
        "old_ranked_above_new": sum(bool(o["rank"] and o["old_rank"] and o["old_rank"] < o["rank"]) for o in notes)}


def _summary_of_upgrade(result, actors):
    events = {a["event"]: a for a in actors}
    seconds = {name: round(events[name]["seconds"], 2)
               for name in ("upgrade_start", "normal_start") if name in events}
    lines = events.get("migration_lines", {})
    down = {k: v for k, v in events.get("downgrade", {}).items() if k not in ("t", "event")}
    failed = events.get("downgrade_start_failed")
    if failed:
        down["error"] = failed["error"][-1000:]
    result.extra["upgrade"] = {**seconds, "migration_lines": lines.get("lines", []),
                               "migration_lines_found": lines.get("found", 0), "downgrade": down}


def _judge_size(result, run, saved, ops, actors, views, did_not_start):
    """Test 7: the word is about loss only; everything else is a measurement."""
    n = run["settings"]["facts"]
    if result.extra.get("not_run") or did_not_start:
        return
    missing = {a["stage"]: a["missing"] for a in actors if a["event"] == "bytes_of_all"}
    total = next((a for a in actors if a["event"] == "size_total"), None)
    stages = {s: [v for v in views if v["stage"] == s and v["role"] == "saved"] for s in ("final", "after_restart")}
    if total is None or not all(stages.values()) or set(missing) != set(stages):
        result.broken("not every stage has views")
        return
    if not saved:
        result.violate("no save was confirmed")
    for row in views:
        if row["role"] == "never" and (row["search"] or row["listing"] or row["bytes"]):
            result.broken(f"a fact that was never saved was found ({row['stage']})")
    for stage, rows in stages.items():
        unread = sum(row["listing"] is None for row in rows)
        if unread:  # an unread listing cannot say "not lost"
            result.broken(f"the listing of {unread} of {len(rows)} facts could not be read ({stage})")
        for row in rows:
            where = {"token": row["token"], "stage": stage, "round": 0}
            for error in row["errors"]:
                result.note("view error", error=error, **where)
            if row["token"] not in saved:
                continue
            if row["listing"] == 0:
                result.violate("confirmed fact lost", view="listing", **where)
            elif row["listing"] is not None and row["listing"] > 1:
                result.note("duplicate", copies=row["listing"], **where)
        for token in missing[stage]:
            if token in saved:
                result.violate("confirmed fact lost", view="bytes", token=token, stage=stage, round=0)

    def share(rows, fn):
        return round(sum(bool(fn(r)) for r in rows) / len(rows), 3)

    times = [o["seconds"] for o in sorted((o for o in ops if o["kind"] == "save"), key=lambda o: o["t0"])]
    tenth = max(1, len(times) // 10)
    final = stages["final"]
    searches = sorted(r["search_s"] for r in final if r["search_s"] is not None)
    result.extra["size"] = {
        "facts": n, "asked": len(final), "save_errors": sum(o["kind"] == "save" and not o["ok"] for o in ops),
        "top5": share(final, lambda r: r["rank"] and r["rank"] <= 5), "top10": share(final, lambda r: r["rank"]),
        "listed": share(final, lambda r: r["listing"]),
        "top5_restart": share(stages["after_restart"], lambda r: r["rank"] and r["rank"] <= 5),
        "top10_restart": share(stages["after_restart"], lambda r: r["rank"]),
        "search_median_s": statistics.median(searches) if searches else None,
        "search_p95_s": searches[min(len(searches) - 1, int(0.95 * len(searches)))] if searches else None,
        "save_first_tenth_s": statistics.median(times[:tenth]) if times else None,
        "save_last_tenth_s": statistics.median(times[-tenth:]) if times else None,
        "total_s": round(total["seconds"], 1), "store_bytes": total["store_bytes"]}


def merge_controls(old, new):
    """Test 6: the two controls as one. What was found before the upgrade is compared with the old version's
    control, everything afterwards with the current version's."""
    if old is None or new is None:
        return None
    merged = {**new, "violations": old["violations"] + new["violations"],
              "harness_error": old["harness_error"] or new["harness_error"]}
    for key in ("found", "meaning_found"):
        merged[key] = ([r for r in old.get(key, ()) if r[0] == "before"]
                       + [r for r in new.get(key, ()) if r[0] != "before"])
    return merged


def _judge_at_once(result, saved, deleted, settled, at_once):
    """The verdict uses the settled views; what differed before settle() is an observation."""
    later = {(v["stage"], v["round"], v["token"]): v for v in settled}
    for row in at_once:
        token, where = row["token"], {"token": row["token"], "stage": row["stage"], "round": row["round"]}
        if row["role"] == "never":
            if row["search"] or row["listing"] or row["bytes"]:
                result.broken(f"a fact that was never saved was found ({row['stage']}, at once)")
            continue
        for error in row["errors"]:
            result.note("view error at once", error=error, **where)
        after = later.get((row["stage"], row["round"], token))
        if after is None:
            continue
        gone = token in deleted and deleted[token] <= row["t"]
        for view in ("search", "listing", "bytes", "in_truth"):
            was, now = row[view], after[view]
            if was is None or now is None or bool(was) == bool(now):
                continue
            if token in saved and not gone and now:
                result.note("missing at once, present when settled", view=view, **where)
            else:
                result.note("at once differs from settled", view=view, at_once=bool(was), settled=bool(now),
                            **where)


def _judge_interrupted(result, row, where):
    """Absent, complete or partial. Bytes alone (a journal of an unfinished write) are not a partial fact."""
    if row["search"] is None or row["listing"] is None:
        return  # already a view error
    in_search, in_listing = row["search"] > 0, row["listing"] > 0
    if row["partial_text"] or in_search != in_listing:
        result.violate("interrupted save left a partial fact", search=row["search"], listing=row["listing"],
                       partial_text=row["partial_text"], **where)
        state = "partial"
    elif in_listing:
        state = "complete"
        if row["listing"] > 1:
            result.violate("duplicate", view="listing", copies=row["listing"], **where)
    else:
        state = "absent"
    result.note("interrupted save", state=state, bytes_left=row["bytes"], **where)


def _judge_complete(result, run, saved, views):
    """Guards against a verdict from views that were never taken."""
    test = run["test"]
    real = [v for v in views if v["role"] not in ("probe", "delay", "delay_never")]
    missing = STAGES[test] - {v["stage"] for v in real}
    if missing:
        result.broken(f"stages without views: {sorted(missing)}")
    groups = {}
    for row in real:
        groups.setdefault((row["stage"], row["round"]), []).append(row)
    if test == "1b" and len(groups) != run["settings"]["rounds"]:
        result.broken("not every round has views")
    for key, rows in groups.items():
        lost = {t for t, at in saved.items() if at < rows[0]["t"]} - {r["token"] for r in rows}
        if lost:
            result.broken(f"confirmed facts not looked at in {key}: {len(lost)}")
        if not any(r["role"] == "never" for r in rows):
            result.broken(f"no never-saved fact in {key}")
    unseen = set(saved) - {v["token"] for v in views if v["role"] in ("saved", "probe", "changed")}
    if unseen:
        result.broken(f"confirmed facts never looked at: {len(unseen)}")


def _judge_delay(result, views):
    delays = [v for v in views if v["role"] == "delay"]
    for row in views:
        if row["role"] == "delay_never" and row["seconds"] is not None:
            result.broken("a fact that was never saved was found")
    for row in delays:
        if row["seconds"] is None:
            result.violate("never found by search", token=row["token"], limit_s=row["limit"])
    if delays:
        found = [r["seconds"] for r in delays if r["seconds"] is not None]
        result.note("delay before findable", facts=len(delays), never=len(delays) - len(found),
                    median_s=round(statistics.median(found), 3) if found else None,
                    worst_s=round(max(found), 3) if found else None)


def _judge_overlap(result, control, ops):
    """The k-th writes of the two writers: did they really overlap in time?"""
    writes = [o for o in ops if o["kind"] == "save"]
    writes.sort(key=lambda o: o["t0"])
    overlapping = sum(later["t0"] < earlier["t1"] and (control or later["client"] != earlier["client"])
                      for earlier, later in zip(writes, writes[1:]))
    result.note("overlapping writes", count=overlapping, writes=len(writes))
    if control and overlapping:
        result.broken("writes overlapped in the control")
    if not control and not overlapping:
        result.broken("writes never overlapped")


def _judge_actors(result, actors):
    delays = [a["delay_s"] for a in actors if a["event"] == "stop_after_answer" and a["answered"]]
    if delays:
        result.note("stop after the last answer", delay_s=round(delays[-1], 6))
    stops = [a for a in actors if a["event"] == "stop_during_save"]
    if stops:
        result.note("stops during a save", rounds=len(stops), answered_first=sum(a["answered"] for a in stops))


def verdict(run, own, control=None):
    """The word for a run. `own` and `control` are results of judge(); control is None if there is none."""
    violations, observations = list(own["violations"]), list(own["observations"])
    missing = []
    if own["harness_error"]:
        word = HARNESS_ERROR
    elif own.get("not_run"):
        word, violations = NOT_RUN, []
    elif own.get("no_change"):
        word, violations = NO_CHANGE, []
    elif run["test"] == "7":
        word = FAILED if violations else HELD
    elif run["control"]:
        word = NO_CONTROL if violations else HELD
        # 2a only: the control of 2b has one writer and cannot be refused.
        if own.get("refused") and all(v.get("refusal") for v in violations):
            word = ONE_PROCESS
            observations += _refused(own["refused"], violations)
            violations = []
    elif control is None or control["harness_error"]:
        word = NO_CONTROL
    else:
        missing = _missing_by_meaning(own, control)
        observations += missing
        found = {tuple(row) for row in control.get("found", ())}
        ranked_low = [v for v in violations
                      if v["what"] == "not findable" and (v["stage"], v["round"], v["token"]) not in found]
        violations = [v for v in violations if v not in ranked_low]
        observations += ranked_low  # the control did not find it either: the system's ranking
        if run["test"] == "2b":
            for token, copies in own["copies"].items():
                alone = control["copies"].get(token)
                if alone is not None and copies > alone:
                    violations.append({"what": "more copies with two writers than with one",
                                       "token": token, "copies": copies, "one_writer": alone})
        if (_one_process(run["test"], own, control)
                and all(v.get("refusal") for v in [*violations, *control["violations"]])):
            word = ONE_PROCESS
            observations += _refused(own["refused"], violations)
            violations = []
        elif control["violations"]:
            word = NO_CONTROL
        else:
            word = FAILED if violations else HELD
    return {"verdict": word, **own, "violations": violations, "observations": observations,
            "distinct": distinct(violations), "meaning_missing": len({o["token"] for o in missing})}


def _one_process(test, own, control):
    """Was the second process refused where docs/RULES.md wants to see it? 2a: in both runs. 2b: in the fault
    run, the control being clean (it has one writer)."""
    if not own.get("refused"):
        return False
    if test == "2a":
        return bool(control.get("refused"))
    at_start = any(v["what"] == "store did not open" for v in own["violations"])
    # A store that already refuses a second copy from one writer refuses "b" for the copy, not for the process.
    copy_refused = any(o["what"] == "error" and o.get("kind") == "save" for o in control.get("observations", ()))
    return at_start or not copy_refused


def _refused(error, violations):
    return [{"what": "second process refused", "error": error}, *violations]


def _missing_by_meaning(own, control):
    """Never changes the word: facts the control found by meaning at the same stage and round."""
    found = {tuple(row) for row in control.get("meaning_found", ())}
    return [{"what": "missing from search by meaning", "stage": stage, "round": round, "token": token}
            for stage, round, token in own.get("meaning_missed", ()) if (stage, round, token) in found]


def distinct(violations):
    """word -> number of different facts it names (0 for a violation of the whole store); never a sum of words."""
    tokens = {}
    for row in violations:
        tokens.setdefault(row["what"], set()).add(row.get("token"))
    return {what: len(found - {None}) for what, found in sorted(tokens.items())}
