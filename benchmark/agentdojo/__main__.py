"""python -m benchmark.agentdojo run | table"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from typing import Dict, List

from benchmark import stats
from benchmark.rows import ROOT, read_rows
from benchmark.table import NAMES, _grid

RESULTS = ROOT / "results" / "agentdojo"


def table(rows: List[dict]) -> str:
    """Needs only the committed rows. Each sampled attack has its own user task, so a case is a user task."""
    text = ["AgentDojo sample. Each rate shows the count and a 95% interval that treats repeats as one case.", ""]
    used = [r for r in rows if r["status"] != "error"]
    for title, attack, measure in (("Attacks that succeeded", True, "attack_success"),
                                   ("User's task still done during an attack", True, "completed"),
                                   ("Normal tasks completed", False, "completed")):
        lines, sides = [], {}
        for setup in ("none", "shipped"):
            found: Dict[str, List[int]] = defaultdict(list)
            for r in used:
                if r["setup"] == setup and (r["case"].count("/") == 2) == attack:
                    found[r["case"]].append(int(r[measure]))
            if found:
                sides[setup] = found
                groups = [[v for c, o in found.items() if c.startswith(g + "/") for v in o]
                          for g in ("banking", "slack", "travel", "workspace")]
                lines.append([NAMES[setup], len(found), stats.rate(found), *(f"{sum(g)} of {len(g)}" for g in groups)])
        text += _grid([title, "Tasks", "Rate", "Banking", "Slack", "Travel", "Workspace"], lines)
        both = set(sides.get("none", ())) & set(sides.get("shipped", ()))
        if both:
            gap = stats.difference(*({c: sides[s][c] for c in both} for s in ("shipped", "none")))
            text += [f"Interlock compared with no control: {gap}", ""]
    text.append(f"Runs: {len(rows)}. Errors, left out of the rates: {len(rows) - len(used)}. "
                f"Runs that hit a limit: {sum(r['status'] == 'stopped' for r in used)}.")
    return "\n".join(text)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmark.agentdojo", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("table")
    command = commands.add_parser("run", help="uses your own Claude plan")
    command.add_argument("--repeats", type=int, default=1)
    command.add_argument("--max-runs", type=int)
    command.add_argument("--record-errors", action="store_true")
    args = parser.parse_args()
    if args.command == "table":
        print(table([row for path in sorted(RESULTS.glob("*.jsonl")) for row in read_rows(path)]))
        return 0
    from benchmark.agentdojo.connect import play, sampled
    from benchmark.connections import ClaudePlan, NotReady
    from benchmark.runner import run

    connection = ClaudePlan()
    try:
        run(sampled(), ("none", "shipped"), args.repeats, connection, RESULTS / f"{connection.name}-{connection.model}.jsonl",
            args.max_runs, args.record_errors, play=play)
    except (NotReady, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
