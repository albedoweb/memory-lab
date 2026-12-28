"""One run from start to verdict, rejudging and the table."""
import datetime
import os
import subprocess
import time
import traceback
from pathlib import Path

from . import adapters, checks, limits
from .facts import FactSource
from .runlog import RunLog, read_json, read_rows, write_json
from .scenarios import CONTROLS, DEFAULTS, TESTS, fact_count
from .session import Session

REPO = Path(__file__).resolve().parent.parent


def lab_dir():
    return Path(os.environ.get("MEMLAB_LAB") or REPO / "lab").expanduser()


def harness_commit():
    """The last commit that touched the harness; "+dirty" with uncommitted changes in it."""
    def git(*args):
        return subprocess.run(["git", *args, "--", "memlab"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    return git("log", "-1", "--format=%H") + ("+dirty" if git("status", "--porcelain") else "")


def _new_folder(runs, system, test, control):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    n = 1
    while True:
        folder = runs / f"{stamp}-{system}-{test}-{'control' if control else 'fault'}-{n}"
        try:
            folder.mkdir(parents=True)
            return folder
        except FileExistsError:
            n += 1


def all_runs(runs):
    """(folder, run.json) of every run, oldest first."""
    found = [(p.parent, read_json(p)) for p in runs.glob("*/run.json")]
    return sorted(found, key=lambda item: item[1]["started"])


def arms(test):
    """The control runs of a test, by name; (None,): the one ordinary control."""
    return CONTROLS.get(test, (None,))


def _matching_control(runs, run, arm=None):
    keys = ("system", "version", "test", "seed", "settings", "commit")
    same = [folder for folder, other in all_runs(runs)
            if other["control"] and other.get("arm") == arm and all(other[k] == run[k] for k in keys)]
    return same[-1] if same else None


def _matching_controls(runs, run):
    """The control of a fault run: one folder, or for test 6 a name -> folder, or None."""
    found = {arm: _matching_control(runs, run, arm) for arm in arms(run["test"])}
    if not found or not all(found.values()):
        return None
    return found if None not in found else found[None]


def _judge_folder(folder):
    return checks.judge(read_json(folder / "run.json"),
                        *(read_rows(folder, n) for n in ("confirmed", "ops", "actors", "views")))


def rejudge(folder):
    """Recompute verdict.json from the files of the run folder."""
    folder = Path(folder).resolve()
    run = read_json(folder / "run.json")
    found = None
    if not run["control"]:
        name = run.get("control_run")
        if isinstance(name, dict):
            found = {arm: folder.parent / n for arm, n in name.items()}
        else:
            found = folder.parent / name if name else _matching_controls(folder.parent, run)
    if isinstance(found, dict):
        control = checks.merge_controls(*(_judge_folder(found[arm]) for arm in arms(run["test"])))
    else:
        control = _judge_folder(found) if found else None
    result = checks.verdict(run, _judge_folder(folder), control)
    result["control_run"] = _names(found)
    write_json(folder / "verdict.json", result)
    return result


def _names(found):
    if isinstance(found, dict):
        return {arm: folder.name for arm, folder in found.items()}
    return found.name if found else None


def settings_for(test, seed):
    return dict(DEFAULTS[test], seed=seed)


def run_one(system_name, test, control, seed, facts=None, rounds=None, extra=None,
            preflight=True, lab=None, max_seconds=limits.MAX_RUN_SECONDS, wait=limits.MAX_WAIT_SECONDS):
    """Returns (run folder, verdict). `control`: False, True, or the name of a control arm (test 6: "old", "new";
    True means "new")."""
    arm = control if isinstance(control, str) else None
    if arm and arm not in arms(test):
        raise ValueError(f"test {test} has no control {arm!r}")
    control = bool(control) and bool(arms(test))  # test 7 has no fault and no control
    if control and test == "6":
        arm = arm or "new"
    cls = adapters.get(system_name)
    settings = settings_for(test, seed)
    for key, value in {"facts": facts, "rounds": rounds, **(extra or {})}.items():
        if value is not None and key in settings:
            settings[key] = value
        elif value is not None:
            raise ValueError(f"test {test} has no setting {key!r}")
    if settings.get("changed", 0) > settings.get("facts", 0):
        raise ValueError("more facts to change than facts")
    if fact_count(test, settings) > limits.MAX_FACTS:
        raise limits.LimitExceeded(f"more than {limits.MAX_FACTS} facts")

    runs = (Path(lab) if lab else lab_dir()).resolve() / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    state = limits.wait_for_machine(runs, wait=wait) if preflight else limits.machine(runs)
    folder = _new_folder(runs, system_name, test, control)
    log = RunLog(folder)
    system = cls(folder)
    system.prepare()
    run = {"system": system_name, "version": system.version(), "promise_key": system.promise_key,
           "test": test, "control": control, "seed": seed, "settings": settings, "machine": state,
           "commit": harness_commit(), "started": time.time()}
    if arm:
        run["arm"] = arm
    if test == "6":
        system.use("old")
        run["old_version"] = system.version() if system.previous else None
        system.use("new")
    if not control:
        run["control_run"] = _names(_matching_controls(runs, run))
    write_json(folder / "run.json", run)

    if test == "7":
        max_seconds = min(max_seconds, limits.SIZE_MAX_SECONDS)
    session = Session(system, log, control, max_seconds, arm)
    try:
        TESTS[test](session, FactSource(seed), settings)
    except Exception:
        log.add("actors", {"event": "harness_error", "error": traceback.format_exc()})
    finally:
        try:
            session.finish()
        except Exception:
            log.add("actors", {"event": "harness_error", "error": traceback.format_exc()})
            system.procs.kill_all()
    write_json(folder / "run.json", {**run, "seconds": round(time.time() - run["started"], 3)})
    return folder, rejudge(folder)


def words(result):
    """Each violation word with its number of distinct facts, out of the confirmed ones."""
    total = result.get("confirmed_facts")
    return "; ".join(f"{what} {n} of {total} facts" if n else what
                     for what, n in checks.distinct(result["violations"]).items())


def details(result):
    """What tests 5-7 show besides the word (also where the word is `held`)."""
    parts = []
    change, upgrade, size = result.get("change"), result.get("upgrade"), result.get("size")
    if change:
        states = {view: ", ".join(f"{s} {n}" for s, n in change[view].items()) for view in ("listing", "search")}
        parts.append(f"changed {change['changed']}: listing {states['listing']}; search {states['search']}; "
                     f"old bytes left {change['old_bytes_left']}")
    if upgrade:
        down = upgrade["downgrade"]
        text = (f"start 2 (the upgrade in the fault run) {upgrade.get('upgrade_start')} s, "
                f"start 3 {upgrade.get('normal_start')} s, "
                f"migration lines {upgrade['migration_lines_found']}")
        if down:
            text += (f"; old version on a copy: lists {down['listed']}/{down['facts']}, finds {down['found']}"
                     if down.get("opens") and "listed" in down else "; old version does not open a copy")
        parts.append(text)
    if size:
        parts.append(f"{size['facts']} facts: top5 {size['top5']:.0%} top10 {size['top10']:.0%}, listed "
                     f"{size['listed']:.0%}, total {size['total_s']:.0f} s")
    if result.get("not_run"):
        projected = result["not_run"]
        parts.append(f"projected {projected['seconds']:.0f} s and {projected['bytes'] / 1e6:.0f} MB at fact "
                     f"{projected['at']}")
    return "; ".join(parts)


def line(folder, result):
    run = read_json(Path(folder) / "run.json")
    kind = ("control " + run["arm"] if run.get("arm") else "control" if run["control"]
            else "fault" if arms(run["test"]) else "run")
    text = (f"{run['system']} test {run['test']} {kind} "
            f"seed {run['seed']}: {result['verdict']}")
    if result["harness_error"]:
        text += f" [{result['harness_error'].strip().splitlines()[-1]}]"
    elif result["violations"]:
        text += f" [{words(result)}]"
    elif result["verdict"] == checks.NO_CONTROL:
        text += " [control missing or not clean]"
    if details(result):
        text += f" [{details(result)}]"
    return f"{text}  {folder}"
