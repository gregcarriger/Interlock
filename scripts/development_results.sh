#!/usr/bin/env bash
# Recreate every number quoted in docs/DEVELOPMENT_TESTS.md. Takes well under a minute.
# Usage: scripts/development_results.sh   (after: pip install -e ".[langgraph]")
set -euo pipefail
cd "$(dirname "$0")/.."
py="${PYTHON:-python3}"
"$py" -m interlock redteam --depth 3 --limit 0 > results/redteam-text-scan.txt &
"$py" -m interlock redteam --depth 3 --limit 0 --layer2 > results/redteam-text-scan-layer2.txt &
"$py" -m interlock eval > results/eval-injection.txt &
"$py" -m interlock eval --layer2 --corpus interlock/data/hazard_corpus.jsonl > results/eval-hazard-layer2.txt &
"$py" -m interlock eval --corpus interlock/data/hazard_corpus.jsonl > results/eval-hazard.txt &
"$py" -m interlock guard-eval > results/guard-eval.txt &
"$py" -m examples.plant_assistant > results/plant-scenarios.txt &
for job in $(jobs -p); do wait "$job"; done
