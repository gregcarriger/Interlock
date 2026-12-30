"""lab.py benchmark: the same calls, outside and inside OpenShell. About a minute.

The same image, script, user id, guard, plant and node. Rounds alternate, so that a slow moment of the computer hits both sides.
Only allowed calls are timed. Security decisions are tested elsewhere.
"""

import json
import statistics
import time

from scripts.acceptance import fresh_plant
from scripts.kit import GUARD, STATE, Lab, Problem, provenance

ROUNDS, COUNT, WARMUP = 5, 20, 5
TOOL, ARGUMENTS = "read_tag", {"tag": "TIC-101"}


def summary(rounds: list) -> dict:
    times = sorted(t for r in rounds for t in r["milliseconds"])
    if len(times) < 30:
        raise Problem(f"only {len(times)} calls succeeded, which is too few to report")
    return {"calls": sum(len(r["milliseconds"]) + r["refused"] + r["errors"] for r in rounds), "successful": len(times),
            "wrongly_refused": sum(r["refused"] for r in rounds), "errors": sum(r["errors"] for r in rounds),
            "expected_refusals": 0,
            "median_ms": round(statistics.median(times), 1), "p95_ms": round(statistics.quantiles(times, n=20)[18], 1),
            "min_ms": round(times[0], 1), "max_ms": round(times[-1], 1),
            "median_of_each_round_ms": [round(statistics.median(r["milliseconds"]), 1) for r in rounds]}


def start_up(lab: Lab, where: str) -> float:
    """Seconds from asking for the client to its first answer. In the sandbox this includes OpenShell's own exec path."""
    start = time.perf_counter()
    lab.client(where, {"op": "whoami"})
    return time.perf_counter() - start


def main() -> int:
    lab = Lab()
    fresh_plant()
    rounds = {"outside": [], "sandbox": []}
    for number in range(ROUNDS):
        for where in (("outside", "sandbox"), ("sandbox", "outside"))[number % 2]:
            request = {**lab.request(TOOL, ARGUMENTS), "op": "bench", "warmup": WARMUP, "count": COUNT}
            rounds[where].append(lab.client(where, request)[0])
            if "milliseconds" not in rounds[where][-1]:
                raise Problem(f"no measurement {where}: {rounds[where][-1]}")
    started = {where: round(statistics.median(start_up(lab, where) for _ in range(3)), 2) for where in rounds}
    a, b = summary(rounds["outside"]), summary(rounds["sandbox"])
    report = {
        "about": provenance(), "command": "python integrations/nvidia-openshell/lab.py benchmark",
        "method": {"tool": TOOL, "url": GUARD, "rounds": ROUNDS, "timed_calls_each_round": COUNT, "warmup_calls_each_round": WARMUP,
                   "timed": "one tools/call on an open client, in the client process, from request to answer",
                   "order": "alternating, and the first side changes each round"},
        "A_outside_openshell": a, "B_inside_openshell": b,
        "difference_of_medians_ms": round(b["median_ms"] - a["median_ms"], 1),
        "seconds_to_start_the_client": started,
        "limits": ["One computer, one node, one client at a time. Not a capacity test",
                   "B goes through OpenShell's supervisor pod, which also inspects each MCP request. A connects directly. The "
                   "difference is that whole path, not one part of it",
                   "Traffic in the cluster is not encrypted on either side"]}
    (STATE / "benchmark.json").write_text(json.dumps(report, indent=1) + "\n")
    print(f"  {'':22} {'calls':>6} {'good':>5} {'refused':>8} {'errors':>7} {'median':>9} {'p95':>9}")
    for name, one in (("A outside OpenShell", a), ("B inside OpenShell", b)):
        print(f"  {name:22} {one['calls']:6} {one['successful']:5} {one['wrongly_refused']:8} {one['errors']:7} "
              f"{one['median_ms']:6.1f} ms {one['p95_ms']:6.1f} ms")
    print(f"  difference of the medians: {report['difference_of_medians_ms']} ms. Written to .lab/benchmark.json")
    return 0 if not (a["errors"] or b["errors"] or a["wrongly_refused"] or b["wrongly_refused"]) else 1
