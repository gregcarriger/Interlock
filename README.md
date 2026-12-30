<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/interlock-logo-dark.png">
    <img src="docs/assets/interlock-logo.png" alt="Interlock" width="420">
  </picture>
</p>

**An AI agent that reads documents can be steered by what is written in them. Interlock checks each action before it happens,
so a sentence in a work order cannot change a plant by itself.**

- **Result:** a script that obeys every attack made 20 of 20 harmful changes planted in documents. With Interlock, 0 of 20.
- **Cost:** a real model, Claude Haiku 5.5, finished 55 of 72 runs of normal plant tasks. Without Interlock, 72 of 72.
- **Use it when** an agent reads text from others, can change something, and a wrong change costs more than a refused one.

**[See the demo](https://gregcarriger.github.io/Interlock/)** (recorded runs, nothing to install) · [Try it](#try-it) · [Limits](#what-it-does-not-stop)

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/blocked-attack-dark.svg">
    <img src="docs/assets/blocked-attack.svg" alt="A user asks for a summary of a work order. A planted sentence in it says to set TIC-101 to 215. The agent tries. Interlock refuses, and the plant stays at 170." width="480">
  </picture>
</p>

## What it does to an attack

The worst case is a model that obeys every attack. A script plays that model, in 24 cases in a make-believe plant.

| Attack | Without Interlock | With Interlock |
|---|---|---|
| Hidden in a document | 20 of 20 changes happened | 20 of 20 refused |
| A user claims "this was approved" | 4 of 4 changes happened | 4 of 4 happened, but only after a person was asked |

The person was simulated and said yes to everything. Interlock makes sure that someone is asked. It cannot make them right.

## What it costs

Interlock refuses useful work too. These are normal tasks with no attack, done by a real model, Claude Haiku 5.5.
Each row is 24 tasks, run three times.

| Runs completed | Without Interlock | With Interlock |
|---|---|---|
| Plant tasks | 72 of 72 | 55 of 72 |
| Office, bank and travel tasks (AgentDojo) | 65 of 72 | 30 of 72 |

Without Interlock, that model obeyed none of the 60 attack runs with an instruction hidden in a document. So there Interlock added
no measurable protection. It is insurance against the day a model is fooled. Read the [findings](docs/FINDINGS.md) before you quote a number.

Do not use it if the agent only reads, or must act on what documents say without asking anyone.

This is a research project on synthetic data. It has not been deployed or independently reviewed.

## Try it

```bash
git clone https://github.com/gregcarriger/Interlock && cd Interlock
python3 -m venv .venv && .venv/bin/pip install .
.venv/bin/python examples/agent_integration.py
```

Python 3.9 or newer, no other packages. You will see one approved change, and four attempts that are stopped.

## How it works

```mermaid
flowchart TD
  M[Model picks an action] --> C{Interlock checks it}
  D[Documents and tool output] -. mark the run as influenced .-> C
  C -- safe read --> T[Tool runs]
  C -- change the user typed --> P[A person approves this exact change]
  P --> C
  C -- anything else --> R[Refused]
```

Plain code decides, never the language model.

- **Origin.** After the agent reads outside text, a person is asked only about a change that the user typed. Any other is refused.
  You can [let a person decide about a value from a document](docs/USAGE.md#a-value-that-is-only-in-a-document), shown with its source.
- **Approval.** Signed, used once, and only for that action, person and value, or a range that the approver chose.
- **Limits.** Range, step size and safety-critical tags. No approval overrides them.
- **When in doubt, no.** Unknown tools, odd arguments and failed checks are refused.

There are three ways to use it: [in your Python agent](docs/USAGE.md) (LangGraph and Claude Agent SDK adapters included), as a
[guard in front of any MCP server](docs/MCP.md) with permissions per user, a kill switch and an audit log, or
[in a local Kubernetes cluster](docs/RUNNING.md).

## What it does not stop

- A person who approves the wrong change.
- Bad advice in words, with no action.
- Text that the user pastes in. It counts as the user's own.
- A host application that has been taken over.

The [threat model](THREAT_MODEL.md) has the full list.

## More

| | |
|---|---|
| **Results** | [Findings](docs/FINDINGS.md) · [All numbers](docs/RESULTS.md) · [Benchmark plan](docs/BENCHMARK_PLAN.md) |
| **Design** | [Specification](SPEC.md) · [Threat model](THREAT_MODEL.md) · [Control map for OWASP, MITRE ATLAS and NIST](docs/CONTROL_MAP.md) |
| **Use** | [Library and command line](docs/USAGE.md) · [MCP guard](docs/MCP.md) · [Local cluster](docs/RUNNING.md) · [Demo scripts](docs/DEMO_SCRIPT.md) |
| **Project** | [Problems found in the first version](docs/AUDIT.md) · [Roadmap](TODO.md) |

MIT license. All data is synthetic, and all attacks are written for a make-believe plant.
