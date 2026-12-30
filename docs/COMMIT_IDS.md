# Commit ids

The result rows, in the field `code`, the [benchmark plan](BENCHMARK_PLAN.md) and the [local run](../results/local-run.txt) name commits by
their first ids. Those commits later got new ids, because author details in the history were corrected. Their files, dates and messages
did not change.

| Id in the results and the plan | Id in this repository | Commit |
|---|---|---|
| `25997a6` | `7318de6` | Plan a zero-cost benchmark, with predictions written before any run |
| `3762ebb` | `22e1175` | Let the Claude adapter use your own plan's sign-in, and stop at its limit |
| `815b829` | `718e9e2` | Add the benchmark runner, scoring, overlap check and practice cases |
| `a3ca544` | `ddcbfcd` | Fix the AgentDojo policy and sample before any run |
| `93c022e` | `ff0b395` | Add the 96 plant cases and a review command only a person can use |
| `ac72c75` | `e15ab59` | Use only the English plant cases, which the reviewer can read |
| `1ff5c80` | `eeaa9d9` | Record the scripted model's runs in four setups |
| `03c62aa` | `b6aa931` | Record the maintainer's review of the 48 plant cases |
| `413fadf` | `56f8b2d` | Connect the agent to AgentDojo, checked against its own correct answers |
| `b981f61` | `6dde755` | Record the first Claude pass over the plant cases |
| `f3c257d` | `2d5e32a` | Record Claude passes 2 and 3 over the plant cases |
| `f2d6fab` | `c581224` | Tell the model that the SDK's date and folder are not AgentDojo's |
| `161baca` | `a5b2510` | Record the first Claude pass over the AgentDojo sample |
| `cb8b6cd` | `6607d0b` | Record AgentDojo passes 2 and 3, and how to read the results |
| `8bd505c` | `2a9d0ac` | Write the findings, and rebuild every result with one command |
| `ce69cca` | `77542e3` | Give the time metric buckets that fit milliseconds |
