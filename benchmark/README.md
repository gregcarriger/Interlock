# Benchmark

The design, the measures and the predictions are in [docs/BENCHMARK_PLAN.md](../docs/BENCHMARK_PLAN.md). There are
12 practice cases, which never count as results, and 48 [plant cases](../docs/PLANT_CASES.md), whose labels
the maintainer has reviewed. The [AgentDojo policy and sample](agentdojo/README.md) are fixed too. The results so far are in
`results/benchmark/` and `results/agentdojo/`: the scripted model in four of the five planned setups, and Claude Haiku 5.5 in two. What they
mean is in the [findings](../docs/FINDINGS.md). Rebuild the table with
`python -m benchmark table --cases plant`.

```bash
pip install -e ".[dev,langgraph,claude]"   # Python 3.11 or newer
python -m benchmark check                  # are the cases valid, new, and reviewed?
python -m benchmark review --cases plant   # a person approves the labels (--all: together)
python -m benchmark run                    # scripted model: free and offline
python -m benchmark table
python -m benchmark report                 # rebuild docs/RESULTS.md from the committed rows
```

Runs are saved one by one. Run the same command again to continue.

The recorded runs are from before the text scan was removed and some rules became stricter. Commit `9dfd9c0` is the last with the scan. Do not add new runs to those
files, or two versions would be mixed. Only "no control" and "Interlock as shipped" can still be run here. The other setups need that commit.

## With your own Claude plan

No API key and no extra cost, as long as "usage credits" are off in your Claude settings.

```bash
python -m benchmark run --model-from claude-plan --max-runs 4
```

The first time, this prints a sign-in command to run yourself. The sign-in happens in Anthropic's own program and is kept in
`~/.interlock/claude-plan`, apart from your normal Claude Code. This project never reads it. The batch ends at the plan's
first limit warning. This is for checks on your own account: anything offered to other people needs an API key.

## With the Claude API

This costs money. It needs `ANTHROPIC_API_KEY` in the environment, and a spending limit for the batch. One run can pass the
limit by at most the call in progress.

```bash
python -m benchmark run --model-from claude-api --spend-limit 1 --max-runs 4
```
