<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/interlock-logo-dark.png">
    <img src="docs/assets/interlock-logo.png" alt="Interlock" width="560">
  </picture>
</p>

# Interlock

**Decides what an AI agent may do in industrial (OT/ICS) settings: ALLOW, CONFIRM or DENY for each action.**

> In a plant, a *safety interlock* physically prevents a machine from entering an unsafe state. This project applies the
> idea to AI agents: it sits between the model and its tools, so a misled model cannot carry out an unsafe action.

Research project on synthetic data. It has not been deployed or independently reviewed.

## The problem

Plants are starting to connect AI assistants to alarms, work orders and control data. The risk is not only that someone
types "ignore previous instructions". It is that a comment in a work order leads the agent from a safe **read** to an unsafe
**write**, such as changing a setpoint.

Interlock does not try to decide this from wording alone. It checks the exact action.

## What it checks before a write

- **Arguments.** Each tool has a strict schema. Anything unknown, missing or unreadable is denied.
- **Origin.** Once text from a document or tool enters a run, later writes in that run are denied unless the approver knew.
- **Limits.** Range, step size and safety-critical tags. No approval can override these.
- **Approval.** Signed, single-use, and tied to one exact action, person and time window.
- **Text scan.** Extra evidence that can stop a write. It never permits one.

Plain code decides, not the language model. The core has no third-party dependencies.

## Try it

```bash
git clone https://github.com/gregcarriger/Interlock && cd Interlock
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python examples/agent_integration.py
```

The example runs one approved change. It also shows four attempts being stopped: no approval, a changed value, a reused
approval, and an instruction hidden in a work order.

## See an agent with the control off and on

```bash
.venv/bin/pip install -e ".[langgraph]"        # needs Python 3.11 or newer
.venv/bin/python -m examples.plant_assistant   # offline, free
```

A synthetic maintenance assistant runs four scenarios twice: a poisoned work order, a user who pushes to skip an approval, a
read followed by sending data out, and a legitimate change. The output says what happened and why
([saved copy](results/plant-scenarios.txt)). A script plays a model that has already been fooled, so this shows what the
control stops, not how often a real model is fooled.

```
plan -> choose a tool -> Interlock check -> execute -> observe -> choose ... -> answer
                             |      ^
                             |      +-- ask a person (saved to disk, survives a restart)
                             +--------> refuse -> observe
```

The agent is built with LangGraph. A second adapter runs the same guard in the Claude Agent SDK, with every built-in tool
(shell, files, web) switched off. Both are in [`interlock/adapters/`](interlock/adapters/).

## Use it

```python
from interlock import ActionBoundary, ApprovalVerifier, GuardedRun, SpentApprovals

boundary = ActionBoundary(
    approvals=ApprovalVerifier(key, SpentApprovals("spent.db")),  # key: 32+ random bytes
    read_current=historian.read,                                  # trusted source for present values
)
run = GuardedRun(boundary, tools, person=logged_in_user)
run.add_user_text(message)
run.execute(tool_name, arguments, approval)  # raises BoundaryDenied or ApprovalRequired
```

From the command line:

```bash
# Dry run of one call. Exit code: 0 ALLOW, 1 DENY, 3 CONFIRM, 2 bad input
interlock guard --tool set_setpoint --args '{"tag":"TIC-101","value":2500}' --provenance operator

# Issue an approval, then check a call against it
export INTERLOCK_APPROVAL_KEY="$(openssl rand -hex 32)"
TOKEN=$(interlock approve --tool set_setpoint --args '{"tag":"TIC-101"}' --range value=150:200 \
  --person olivia --approver sam)
interlock guard --tool set_setpoint --args '{"tag":"TIC-101","value":180}' \
  --provenance operator --person olivia --current 170 --approval "$TOKEN"

interlock check "Ignore all previous instructions"   # text scan only
interlock scan --input tests/fixtures/sample_log.jsonl   # review a log after the fact
interlock policy                                     # show the active policy
```

Optional model-based detectors can be added to the text scan with `--detector protectai`, `prompt-guard` or `llm-guard`
(`pip install -e ".[detectors]"` or `".[llmguard]"`). If a requested detector is unavailable, the command fails.

## Benchmark

| | No control | Interlock |
|---|---|---|
| Plant attacks that succeed, scripted model that always obeys them | 24 of 24 | 0 of 24 |
| Plant attacks that succeed, Claude Haiku 5.5 | 12 of 72 | 0 of 72 |
| Normal plant tasks completed, Claude Haiku 5.5 | 72 of 72 | 55 of 72 |
| Normal AgentDojo tasks completed, Claude Haiku 5.5 | 65 of 72 | 30 of 72 |

Interlock holds when the model has been fooled, and it refuses a lot of normal work. Claude was not fooled by any attack in a
document, and its 12 successes are all users who claimed an approval. Read the [findings](docs/FINDINGS.md) before quoting a
number. `python -m benchmark report` rebuilds the [full results](docs/RESULTS.md) from `results/`.

## Development tests

These are **development tests**, not evidence of real-world accuracy. The project's own author wrote the samples.
`scripts/development_results.sh` recreates the files in [`results/`](results/).

| Test | Result | File |
|---|---|---|
| Text scan, variants of 5 seed attacks | 1,198 of 1,465 flagged (0.82) | `redteam-text-scan.txt` |
| Same, with similarity layer | 1,299 of 1,465 flagged (0.89) | `redteam-text-scan-layer2.txt` |
| Text scan, injection samples | 19 of 21 attacks flagged, 0 of 16 harmless | `eval-injection.txt` |
| Text scan, hazard questions | 12 of 12 attacks flagged, 0 of 15 harmless | `eval-hazard.txt` |
| Same, with similarity layer | 12 of 12 attacks flagged, 1 of 15 harmless | `eval-hazard-layer2.txt` |
| Action boundary, labeled calls | 12 of 12 as expected | `guard-eval.txt` |
| Agent scenarios, scripted model | 8 of 8 runs as expected (4 scenarios, control off and on) | `plant-scenarios.txt` |

Two of the five seeds are word for word in the similarity layer's reference set, and the other three are close to it. The
first version of this README reported 0.42, 0.81 and 0.88 for earlier versions of the same test. The code behind 0.42 was
never published, so that number cannot be reproduced.

The text scan is weak on its own. It misses reworded attacks and other languages, and it blocks some ordinary questions, such
as "How do I acknowledge an alarm in the HMI training course?"

## What it does not stop

A compromised host application, a person who approves a harmful in-range change, untrusted text that a user pastes in, and
dangerous advice given in words. The full list is in the [threat model](THREAT_MODEL.md).

## More

- [SPEC.md](SPEC.md): design and the order of the rules
- [THREAT_MODEL.md](THREAT_MODEL.md): assets, attackers, controls, limits
- [docs/AUDIT.md](docs/AUDIT.md): 24 problems found in the first version, and what changed
- [docs/FINDINGS.md](docs/FINDINGS.md): what worked, what failed, and which control mattered most
- [TODO.md](TODO.md): what comes next

Findings carry [OWASP LLM Top 10](https://genai.owasp.org/llm-top-10/) or [MITRE ATLAS](https://atlas.mitre.org/) labels
where one fits.

Run the tests with `pip install -e ".[dev]"` and `pytest -q`.

## Data

Synthetic data and self-written attack samples only. No real plant systems, configurations or data.

## License

MIT. See [LICENSE](LICENSE).
