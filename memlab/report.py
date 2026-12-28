"""Tables over the run folders: verdicts system x test over all seeds, then the observations that matter."""
import json
import re
import statistics
from pathlib import Path

from . import checks, runner, series
from .runlog import read_json
from .scenarios import TESTS

SHORT = {"confirmed fact lost": "lost"}
AT_ONCE = ("missing at once, present when settled", "at once differs from settled")


def _collect(lab, series_name):
    """(system, test) -> {"fault"|"control": verdicts of the latest run per seed}, repeated harness errors."""
    runs = (Path(lab) if lab else runner.lab_dir()) / "runs"
    wanted = {r["run"] for r in series.rows(series_name, lab)} if series_name else None
    cells, repeated = {}, {}
    for folder, run in runner.all_runs(runs):  # oldest first, so the latest wins
        if wanted is not None and folder.name not in wanted:
            continue
        path = folder / "verdict.json"
        result = read_json(path) if path.exists() else {
            "verdict": checks.HARNESS_ERROR, "violations": [], "observations": []}
        cell = cells.setdefault((run["system"], run["test"]), {"fault": {}, "control": {}})
        seeds = cell["control" if run["control"] else "fault"]
        key = (run["version"], run["seed"], json.dumps(run["settings"], sort_keys=True), run.get("arm"))
        if seeds.get(key, {}).get("verdict") == checks.HARNESS_ERROR:
            repeated[run["system"], run["test"]] = repeated.get((run["system"], run["test"]), 0) + 1
        seeds[key] = result
    return cells, repeated


def _span(values, form="{}"):
    low, high = form.format(min(values)), form.format(max(values))
    return low if low == high else f"{low}-{high}"


def _counts(results):
    words = [r["verdict"] for r in results]
    return ", ".join(f"{w} {words.count(w)}/{len(words)}" for w in dict.fromkeys(words))


def _cell(cell, repeated):
    if not cell:
        return "not run"
    fault, control = list(cell["fault"].values()), list(cell["control"].values())
    parts = [_counts(fault)] if fault else ["no fault run"]
    judged = [(r, checks.distinct(r["violations"])) for r in fault
              if r["verdict"] in (checks.HELD, checks.FAILED)]
    for what in sorted({w for _, found in judged for w in found}):
        facts = [found.get(what, 0) for _, found in judged]
        if not any(facts):
            parts.append(SHORT.get(what, what))
            continue
        totals = [r.get("confirmed_facts") for r, _ in judged]
        parts.append(f"{SHORT.get(what, what)} {_span(facts)} of {_span(totals)}")
    if any(r["verdict"] not in (checks.HELD, checks.ONE_PROCESS, checks.NO_CHANGE) for r in control):
        parts.append(f"control: {_counts(control)}")
    if repeated:
        parts.append(f"harness errors repeated: {repeated}")
    return ", ".join(parts)


def _apart(results, control):
    """The two results that never change the word (docs/RULES.md)."""
    found = []
    stuck = [sum(bool(r.get("background_unfinished")) for r in runs) for runs in (control, results)]
    if any(stuck):
        found.append(f"background work not finished: control {stuck[0]}/{len(control)} runs, "
                     f"fault {stuck[1]}/{len(results)} runs")
    asked = [r for r in results if r.get("meaning_found") or r.get("meaning_missed")]
    if asked:
        missing = [r["meaning_missing"] for r in asked if r.get("meaning_missing")]
        found.append(f"missing by meaning: {_span(missing or [0])} facts in {len(missing)}/{len(asked)} runs")
    return found


def _observed(test, results, control):
    """Short texts over the fault runs of all seeds."""
    def notes(result, *what):
        return [o for o in result["observations"] if o["what"] in what]

    found = []
    medians = [r["save_median_s"] * 1000 for r in results if r.get("save_median_s") is not None]
    if medians:
        found.append(f"save median {_span(medians, '{:.2f}')} ms")
    if test == "3":
        delays = [o for r in results for o in notes(r, "delay before findable")]
        hit = [o for o in delays if o["median_s"] is not None]
        if hit:
            found.append(f"delay median {_span([o['median_s'] for o in hit], '{:.3f}')} s, "
                         f"worst {max(o['worst_s'] for o in hit):.3f} s")
        if delays:
            found.append(f"never found {sum(o['never'] for o in delays)}")
    if test == "4":
        left = [notes(r, "bytes left after a delete") for r in results]
        # record ids in names differ from run to run: memory.db stays, 3f9a....md becomes *.md
        kinds = sorted({re.sub(r"[0-9a-f]{8,}|\d{3,}", "*", Path(f).name)
                        for rows in left for o in rows for f in o["files"]})
        facts = [len({o["token"] for o in rows}) for rows in left]
        found.append(f"deleted text left in {', '.join(kinds)} ({_span(facts)} facts)" if kinds
                     else "no deleted text left")
    if test == "1b":
        states = [o["state"] for r in results for o in notes(r, "interrupted save")]
        found.append("interrupted absent/complete/partial "
                     + "/".join(str(states.count(s)) for s in ("absent", "complete", "partial")))
    empty = [r["empty_files"] for r in results if r.get("empty_files") is not None]
    if empty and (test == "1b" or any(empty)):
        found.append(f"empty files {_span(empty)}")
    if test == "2a":
        overlap = [o for r in results for o in notes(r, "overlapping writes")]
        if overlap:
            found.append(f"overlap {_span([o['count'] for o in overlap])} of "
                         f"{_span([o['writes'] for o in overlap])} writes")
    differ = [len({o.get("token") for o in notes(r, *AT_ONCE)}) for r in results]
    if any(differ):
        found.append(f"at once differs from settled: {_span(differ)} facts")
    refused = [r for r in results if r["verdict"] == checks.ONE_PROCESS]
    if refused:
        found.append("second process refused: " + refused[-1]["refused"].strip().splitlines()[-1]
                     .replace(str(Path.home()), "~")[-200:])
    shown = list(dict.fromkeys(filter(None, map(runner.details, results))))
    return found + shown + _apart(results, control)


def _layout(rows):
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows)


def _sizes(cells, systems):
    """Test 7 has its own table: one row per run, measurements beside the word about loss."""
    def ms(seconds):
        return "-" if seconds is None else f"{seconds * 1000:.1f}"

    rows = []
    for system in systems:
        for key, result in cells.get((system, "7"), {}).get("fault", {}).items():
            settings = json.loads(key[2])
            row = [system, str(settings["facts"]), str(key[1]), result["verdict"]]
            size = result.get("size")
            if size:
                row += [f"{size['top5']:.0%}", f"{size['top10']:.0%}", f"{size['top10_restart']:.0%}",
                        f"{size['listed']:.0%}", f"{ms(size['save_first_tenth_s'])}/{ms(size['save_last_tenth_s'])}",
                        f"{ms(size['search_median_s'])}/{ms(size['search_p95_s'])}", f"{size['total_s']:.0f}",
                        f"{size['store_bytes'] / 1e6:.1f}", ""]
            else:
                row += ["-"] * 8 + [runner.details(result)]
            rows.append(row)
    if not rows:
        return ""
    rows.sort(key=lambda r: (systems.index(r[0]), int(r[1]), int(r[2])))
    head = ["system", "facts", "seed", "loss", "top5", "top10", "top10 restart", "listed",
            "save first/last tenth ms", "search median/p95 ms", "total s", "store MB", "note"]
    return "test 7, size\n" + _layout([head, *rows])


def table(lab=None, series_name=None):
    cells, repeated = _collect(lab, series_name)
    if not cells:
        return "no runs"
    systems = list(dict.fromkeys(s for s, _ in cells))
    tests = [t for t in TESTS if t != "7" and any((s, t) in cells for s in systems)]
    sizes = _sizes(cells, systems)
    if not tests:
        return sizes
    verdicts = [["system", *tests]] + [[s, *(_cell(cells.get((s, t)), repeated.get((s, t))) for t in tests)]
                                       for s in systems]
    observed = [["system", "test", "observations (fault runs, range over seeds)"]]
    for s in systems:
        for t in tests:
            cell = cells.get((s, t), {})
            results, control = list(cell.get("fault", {}).values()), list(cell.get("control", {}).values())
            if results:
                observed.append([s, t, "; ".join(_observed(t, results, control))])
    return "\n\n".join(filter(None, (_layout(verdicts), _layout(observed), sizes)))
