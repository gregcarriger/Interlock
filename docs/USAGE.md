# Using Interlock

The core needs Python 3.9 or newer and nothing else. The commands assume a clone with `.venv`, as in the
[README](../README.md#try-it), and that it is active: `source .venv/bin/activate`.

## In your own code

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

`execute()` never asks anyone. Call `run.review(tool_name, arguments)` first: it says ALLOW, CONFIRM or DENY, and for CONFIRM it gives what to
show the person. It refuses to ask about a change that only a document wants. The [agent adapters](#an-agent-with-the-control-off-and-on)
do this for you. Use one `boundary` for all runs on one plant, because it also makes changes wait for each other.

`key`, `historian`, `tools`, `logged_in_user` and `message` are yours. [`examples/agent_integration.py`](../examples/agent_integration.py)
is a complete program.

## From the command line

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

## An agent with the control off and on

```bash
.venv/bin/pip install -e ".[langgraph]"        # needs Python 3.11 or newer
.venv/bin/python -m examples.plant_assistant   # offline, free
```

A synthetic maintenance assistant runs five scenarios twice: a poisoned work order, a user who pushes to skip an approval, a
read followed by sending data out, a legitimate change, and a useful task that Interlock refuses. The output says what happened and why
([saved copy](../results/plant-scenarios.txt)). A script plays a model that has already been fooled, so this shows what the
control stops, not how often a real model is fooled.

```
plan -> choose a tool -> Interlock check -> execute -> observe -> choose ... -> answer
                             |      ^
                             |      +-- ask a person (saved to disk, survives a restart)
                             +--------> refuse -> observe
```

The agent is built with LangGraph. A second adapter runs the same guard in the Claude Agent SDK, with every built-in tool
(shell, files, web) switched off. Both are in [`interlock/adapters/`](../interlock/adapters/).

## In front of an MCP server

See [MCP.md](MCP.md). To run it in a local Kubernetes cluster, see [RUNNING.md](RUNNING.md).

## Rebuild the results

| Command | Makes |
|---|---|
| `python -m benchmark report` | [RESULTS.md](RESULTS.md), from the recorded rows |
| `scripts/development_results.sh` | the [development tests](DEVELOPMENT_TESTS.md) |
| `python -m examples.plant_assistant.demo` | the data of the [demo page](index.html) |
| `python -m examples.plant_mcp` | [results/mcp-guard.txt](../results/mcp-guard.txt) |

## Tests

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
```

Tests of an adapter are skipped when its extra is not installed.
