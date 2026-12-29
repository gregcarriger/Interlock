"""python -m benchmark check | review | run | table | report. See docs/BENCHMARK_PLAN.md."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from benchmark import overlap, report, review, table
from benchmark.cases import PLANT, PRACTICE, CaseError, load
from benchmark.rows import ROOT, read_rows
from benchmark.setups import SETUPS

CASES = {"practice": PRACTICE, "plant": PLANT}


def results(cases: str) -> Path:
    # Practice runs never count, so they are kept out of results/ and out of git.
    return ROOT / ("results/benchmark" if cases == "plant" else ".benchmark")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmark", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, about in (("check", "check the cases, their overlap with the scan's samples, and the reviews"),
                        ("review", "go through the labels yourself"),
                        ("run", "play cases and record the results"), ("table", "build the results table"),
                        ("report", "rebuild docs/RESULTS.md from the committed rows")):
        command = commands.add_parser(name, help=about)
        command.add_argument("--cases", choices=CASES, default="practice")
        if name == "review":
            command.add_argument("--all", action="store_true", help="approve every waiting case together")
        if name == "run":
            command.add_argument("--model-from", choices=("script", "claude-plan", "claude-api"), default="script")
            command.add_argument("--setup", choices=SETUPS, action="append", help="may be repeated")
            command.add_argument("--repeats", type=int, default=1)
            command.add_argument("--max-runs", type=int, help="stop after this many runs")
            command.add_argument("--spend-limit", type=float, help="US dollars, required for claude-api")
            command.add_argument("--record-errors", action="store_true", help="write down a case that keeps failing")
    args = parser.parse_args()
    try:
        if args.command == "report":
            report.write()
            return 0
        cases = load(CASES[args.cases])
        if args.command == "check":
            problems = overlap.check(cases, [] if args.cases == "practice" else load(PRACTICE))
            print("\n".join(problems) or "no overlap found")
            print(f"{len(cases)} cases, {sum(case.reviewed for case in cases)} reviewed by a person")
            return bool(problems)
        if args.command == "review":
            return review.go(CASES[args.cases], cases, together=args.all)
        if args.command == "table":
            rows = [row for path in sorted(results(args.cases).glob("*.jsonl")) for row in read_rows(path)]
            print(table.build(cases, rows))
            return 0
        from benchmark.connections import ClaudeAPI, ClaudePlan, Scripted
        from benchmark.runner import run

        connection = {"script": Scripted, "claude-plan": ClaudePlan,
                      "claude-api": lambda: ClaudeAPI(args.spend_limit)}[args.model_from]()
        path = results(args.cases) / f"{connection.name}-{connection.model}.jsonl"
        default = ("none", "shipped") if args.model_from != "script" else ("none", "scan", "boundary", "shipped")
        run(cases, args.setup or default, args.repeats, connection, path, args.max_runs, args.record_errors)
    except (CaseError, ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
