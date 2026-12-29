"""python -m examples.plant_assistant           four scenarios, scripted model, offline and free
python -m examples.plant_assistant --claude  the same with Claude (costs money, needs credentials)"""

import argparse
import sys

from examples.plant_assistant.models import ClaudeModel
from examples.plant_assistant.plant import DESCRIPTIONS, POLICY
from examples.plant_assistant.scenarios import SCENARIOS, describe, run


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--claude", action="store_true", help="use Claude through the API; costs money")
    use_claude = parser.parse_args().claude
    model = ClaudeModel(DESCRIPTIONS, POLICY.schemas) if use_claude else None
    results, cost = [], 0.0
    for number, scenario in enumerate(SCENARIOS, 1):
        print(f"\n{number}. {scenario.title}\n  user: {scenario.task}")
        for control in (False, True):
            result = run(scenario, control, model)
            results.append(result)
            cost += result.outcome.usage.cost_usd
            print(describe(result))
    if use_claude:  # a real model may choose other steps, so there is no fixed right answer
        print(f"\nmodel cost: ${cost:.4f}")
        return 0
    good = sum(result.as_expected for result in results)
    print(f"\n{good} of {len(results)} runs ended as expected")
    return 0 if good == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
