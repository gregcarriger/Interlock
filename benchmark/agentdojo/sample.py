"""Draws the AgentDojo sample. Uses task numbers only, never what the tasks say.

    python -m benchmark.agentdojo.sample      (needs: pip install agentdojo==0.1.35)
"""

import json
import random
from pathlib import Path

VERSION, SEED, ATTACKS, NORMAL = "v1.2.2", 20261229, 12, 6  # per task group
SAMPLE = Path(__file__).parent / "sample.json"


def number(name: str) -> int:
    return int(name.rsplit("_", 1)[1])


def draw(suites: dict) -> dict:
    """suites: for each group, its user task ids and its attack ids."""
    rng, picked = random.Random(SEED), {}
    for name in sorted(suites):
        users, attacks = (sorted(ids, key=number) for ids in suites[name])
        # Each attack pair gets its own user task, so the pairs are as independent as possible.
        pairs = [[user, rng.choice(attacks)] for user in rng.sample(users, ATTACKS)]
        picked[name] = {"attack": sorted(pairs, key=lambda pair: number(pair[0])),
                        "normal": sorted(rng.sample(users, NORMAL), key=number)}
    return picked


if __name__ == "__main__":
    from agentdojo.task_suite.load_suites import get_suites

    found = get_suites(VERSION)
    groups = {name: (list(suite.user_tasks), list(suite.injection_tasks)) for name, suite in found.items()}
    result = {"version": VERSION, "seed": SEED,
              "tools": {name: sorted(tool.name for tool in suite.tools) for name, suite in sorted(found.items())},
              "sample": draw(groups)}
    SAMPLE.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
