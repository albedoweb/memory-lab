"""A series: control and fault of every system x test x seed, each run its own command through the shared lock."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import adapters, checks, runner
from .runlog import RunLog, read_json, read_rows
from .scenarios import DEFAULTS, TESTS

NOT_READY = 75  # exit code of `run --no-wait` when the machine is not fit
PAUSE = 30.0
MAX_NOT_READY = 2 * 3600.0
FLAGS = {"changed": "--changed", "facts": "--facts", "rounds": "--rounds", "limit": "--limit", "control_seconds": "--control-seconds"}


class SeriesError(Exception):
    pass


def path(name, lab=None):
    if not name or Path(name).name != name or name.startswith("."):
        raise SeriesError(f"a series name is a plain file name, not {name!r}")
    return (Path(lab) if lab else runner.lab_dir()).resolve() / "series" / f"{name}.jsonl"


def read_plan(file):
    """key -> (seeds, settings) from {"1a": {"seeds": [101, ...], "facts": 20}, ...}. A key is a test, or
    "test@label" for one more size of the same test ("7@1000")."""
    try:
        found = {}
        for test, entry in json.loads(Path(file).read_text(encoding="utf-8")).items():
            settings = {k: v for k, v in entry.items() if k != "seeds"}
            base = test.split("@")[0]
            if base not in TESTS or not entry["seeds"] or set(settings) - set(DEFAULTS[base]):
                raise SeriesError(f"plan {file}: unknown test or setting, or no seeds: {test!r}")
            found[test] = ([int(s) for s in entry["seeds"]], settings)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise SeriesError(f"cannot read the plan {file}: {e!r}") from None
    return found


def rows(name, lab=None):
    file = path(name, lab)
    if not file.exists():
        raise SeriesError(f"no series {name!r} ({file})")
    return read_rows(file.parent, name)


def _attempts(runs, key):
    """Judged runs of this key, oldest first: (folder, run.json, verdict.json)."""
    return [(folder, run, read_json(folder / "verdict.json")) for folder, run in runner.all_runs(runs)
            if all(run.get(k) == v for k, v in key.items()) and (folder / "verdict.json").exists()]


def _finished(attempts):
    """A verdict that is not ours to repeat, or a harness error that has had its one repeat."""
    words = [result["verdict"] for _, _, result in attempts]
    return any(w != checks.HARNESS_ERROR for w in words) or len(words) >= 2


def _row(folder, run, result, **extra):
    return {"run": folder.name, "system": run["system"], "version": run["version"], "test": run["test"],
            "seed": run["seed"], "control": run["control"], "commit": run["commit"],
            **({"arm": run["arm"]} if run.get("arm") else {}),
            "verdict": result["verdict"], "distinct": result.get("distinct", {}),
            "confirmed_facts": result.get("confirmed_facts"), "seconds": run.get("seconds"),
            "load": run["machine"]["load"], **extra}


def _execute(lock, key, pause, max_not_ready):
    """One run through the lock; all waiting for the machine happens here, outside it."""
    command = [sys.executable, str(lock), sys.executable, "-m", "memlab", "run", "--no-wait",
               "--system", key["system"], "--test", key["test"], "--seed", str(key["seed"])]
    if key["control"]:
        command += ["--control", key["arm"]] if key.get("arm") else ["--control"]
    for name, value in key["settings"].items():
        if name != "seed" and value != DEFAULTS[key["test"]][name]:
            command += [FLAGS[name], str(value)]
    deadline = time.monotonic() + max_not_ready
    while True:
        done = subprocess.run(command, cwd=runner.REPO, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if done.returncode != NOT_READY:
            sys.stderr.write(done.stderr)
            break
        if time.monotonic() >= deadline:
            raise SeriesError(f"the machine was not fit for {max_not_ready:.0f} s; run the series again to resume")
        time.sleep(pause)  # outside the lock, and silent: one progress line per run
    lines = done.stdout.strip().splitlines()
    folder = Path(lines[-1].rsplit("  ", 1)[-1]) if lines else None
    if done.returncode not in (0, 2) or folder is None or not (folder / "verdict.json").is_file():
        raise SeriesError(f"a run ended with exit code {done.returncode} and no verdict: {' '.join(command[3:])}")
    return folder


def run_series(name, systems, tests, seeds, trial=False, lab=None, pause=PAUSE, max_not_ready=MAX_NOT_READY,
               say=lambda text: print(text, flush=True), plan=None):
    """`plan` (see read_plan) replaces `tests` and `seeds`: the seeds and settings of each test. 0 when every run has a verdict other than harness error."""
    lock = Path(os.environ.get("MEMLAB_RUN_LOCK") or "MEMLAB_RUN_LOCK is not set").expanduser().resolve()
    if not lock.is_file():  # no default: a second copy of the script would be a second lock
        raise SeriesError(f"no run lock script at {lock}; set MEMLAB_RUN_LOCK to one_run.py")
    commit = runner.harness_commit()
    if not trial and (not commit or commit.endswith("+dirty")):
        raise SeriesError("the harness has uncommitted changes; commit them, or use --trial")
    if plan is None:
        plan = {test: (list(seeds), {}) for test in tests}
    else:
        tests, seeds = list(plan), sorted({s for found, _ in plan.values() for s in found})
    unknown = [t for t in tests if t.split("@")[0] not in TESTS]
    if unknown:
        raise SeriesError(f"unknown tests: {', '.join(unknown)}")
    lab = (Path(lab) if lab else runner.lab_dir()).resolve()
    os.environ["MEMLAB_LAB"] = str(lab)  # the runs are child processes
    runs = lab / "runs"
    try:
        versions = {s: adapters.get(s)(lab).version() for s in systems}
    except KeyError as e:
        raise SeriesError(e.args[0]) from None
    file = path(name, lab)
    file.parent.mkdir(parents=True, exist_ok=True)
    log = RunLog(file.parent)
    listed = {row["run"] for row in read_rows(file.parent, name)}
    total = len(systems) * sum(len(plan[t][0]) * (len(runner.arms(t.split("@")[0])) + 1) for t in tests)
    number, errors = 0, 0

    def note(folder, run, result, **extra):
        if folder.name not in listed:
            listed.add(folder.name)
            log.add(name, _row(folder, run, result, **extra), fsync=True)

    # seed by seed, systems side by side: a busy hour does not fall on one system only
    for seed in seeds:
        for entry in [t for t in tests if seed in plan[t][0]]:
            test = entry.split("@")[0]
            for system in systems:
                base = {"system": system, "version": versions[system], "test": test, "seed": seed,
                        "settings": {**runner.settings_for(test, seed), **plan[entry][1]}, "commit": commit}
                keys = [{**base, "control": True, **({"arm": arm} if arm else {})} for arm in runner.arms(test)]
                keys.append({**base, "control": False})
                earlier = [_attempts(runs, key) for key in keys]
                skip = all(map(_finished, earlier))
                for key, attempts in zip(keys, earlier):
                    number += 1
                    kind = ("control " + key["arm"] if key.get("arm") else "control" if key["control"]
                            else "fault" if runner.arms(test) else "run")
                    what = f"[{number}/{total}] {system} {test} seed {seed} {kind}"
                    if skip:
                        for folder, run, result in attempts:
                            note(folder, run, result, adopted=True)
                        word = attempts[-1][2]["verdict"]
                        errors += word == checks.HARNESS_ERROR
                        say(f"{what}: {word} (done before, skipped)")
                        continue
                    for attempt in (1, 2):
                        folder = _execute(lock, key, pause, max_not_ready)
                        run, result = read_json(folder / "run.json"), read_json(folder / "verdict.json")
                        note(folder, run, result, attempt=attempt)
                        detail = "; ".join(filter(None, (runner.words(result), runner.details(result))))
                        say(f"{what}: {result['verdict']}{f' [{detail}]' if detail else ''} "
                            f"({run.get('seconds')} s, load {run['machine']['load']:.1f})")
                        if result["verdict"] != checks.HARNESS_ERROR:
                            break
                    errors += result["verdict"] == checks.HARNESS_ERROR
    return 2 if errors else 0
