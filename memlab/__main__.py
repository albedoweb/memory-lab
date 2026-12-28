"""python3.12 -m memlab run|series|table|export|rejudge"""
import argparse
import sys

from . import checks, export, limits, report, runner, series
from .scenarios import TESTS


def main(argv=None):
    parser = argparse.ArgumentParser(prog="memlab")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="ONE run")
    run.add_argument("--system", required=True)
    run.add_argument("--test", required=True, choices=list(TESTS))
    run.add_argument("--control", nargs="?", const=True, default=False, choices=["old", "new"],
                     help="test 6: old (the previous version all the way) or new (the current one, the default)")
    run.add_argument("--seed", type=int, required=True)
    run.add_argument("--facts", type=int)
    run.add_argument("--rounds", type=int)
    run.add_argument("--changed", type=int, help="test 5: how many of the facts are changed")
    run.add_argument("--limit", type=float, help="test 3: seconds to wait for a fact")
    run.add_argument("--control-seconds", type=float, help="test 3: how long the control looks")
    run.add_argument("--no-wait", action="store_true",
                     help=f"check the machine once; exit {series.NOT_READY} if it is not fit")
    many = commands.add_parser("series", help="control and fault of every combination, through the run lock")
    for name in ("--systems", "--name"):
        many.add_argument(name, required=True)
    for name in ("--tests", "--seeds"):
        many.add_argument(name)
    many.add_argument("--plan", help="JSON file with seeds and settings per test, instead of --tests and --seeds")
    many.add_argument("--trial", action="store_true", help="not counted: uncommitted harness changes are allowed")
    commands.add_parser("table").add_argument("--series", help="only the runs of this series")
    out = commands.add_parser("export", help="copy the records of a series without home, host or user names")
    out.add_argument("--series", required=True)
    out.add_argument("--out", required=True)
    commands.add_parser("rejudge").add_argument("rundir")
    args = parser.parse_args(argv)

    try:
        if args.command == "table":
            print(report.table(series_name=args.series))
            return 0
        if args.command == "series":
            if bool(args.plan) == bool(args.tests or args.seeds) or bool(args.tests) != bool(args.seeds):
                raise series.SeriesError("give either --plan, or both --tests and --seeds")
            if args.plan:
                tests, seeds, plan = (), (), series.read_plan(args.plan)
            else:
                tests, seeds, plan = args.tests.split(","), [int(s) for s in args.seeds.split(",")], None
            return series.run_series(args.name, args.systems.split(","), tests, seeds, trial=args.trial, plan=plan)
        if args.command == "export":
            print(f"exported {export.export(args.series, args.out)} runs to {args.out}")
            return 0
    except (series.SeriesError, export.ExportError) as e:
        print(f"memlab: {e}", file=sys.stderr)
        return 2
    if args.command == "rejudge":
        folder, result = args.rundir, runner.rejudge(args.rundir)
    else:
        try:
            folder, result = runner.run_one(args.system, args.test, args.control, args.seed, args.facts,
                                            args.rounds,
                                            {"changed": args.changed, "limit": args.limit, "control_seconds": args.control_seconds},
                                            wait=0 if args.no_wait else limits.MAX_WAIT_SECONDS)
        except limits.NotReady as e:
            print(f"memlab: {e}", file=sys.stderr)
            return series.NOT_READY
        except (KeyError, ValueError, limits.LimitExceeded) as e:
            print(f"memlab: {e}", file=sys.stderr)
            return 2
    print(runner.line(folder, result))
    return 2 if result["verdict"] == checks.HARNESS_ERROR else 0


if __name__ == "__main__":
    sys.exit(main())
