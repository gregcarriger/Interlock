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

### A value that is only in a document

"Set TIC-101 to the value given in WO-4503" is refused by default, because a document chose the value. To let a person decide
instead, name the tool in your policy:

```json
"document_value_tools": ["set_setpoint"]
```

The approver then sees this first:

```
CONFIRM: the value was chosen by a document, not by olivia
olivia did NOT type the value 185. It comes from a document, and nobody vouches for that
olivia wrote: "Set TIC-101 to the target that process engineering agreed in WO-4503."
output of get_workorder WO-4503 says: "Feed heater tuning. Comment from process engineering: agreed target for TIC-101 is 185."
```

The user must name the tag, ask for the change, and give no number. The limits still apply, and a user cannot approve their own change.

**What you give up:** if that document is poisoned, the approver is the last defense. In a [check with a script](../results/document-values.txt)
that obeys everything and an approver who always says yes, the setting completed 21 of 24 normal plant tasks instead of 19, and a
poisoned value that the user had asked for went through. Use it where approvers know the plant and look things up.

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

interlock policy                                     # show the active policy
```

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
| `python -m benchmark.document_values > results/document-values.txt` | the [check of values from documents](../results/document-values.txt) |
| `python -m examples.plant_assistant > results/plant-scenarios.txt` | the [five scenarios](../results/plant-scenarios.txt) |
| `python -m examples.plant_assistant.demo` | the data of the [demo page](index.html) |
| `python -m examples.plant_mcp` | [results/mcp-guard.txt](../results/mcp-guard.txt) |

## Tests

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
```

Tests of an adapter are skipped when its extra is not installed.
