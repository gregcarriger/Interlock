# The guard in front of an MCP server

MCP is the common way to give an agent tools. This guard sits between any MCP client and an MCP server. Neither has to
change. It runs over HTTP and follows the [MCP specification of 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28).

```mermaid
flowchart LR
  A[Agent] -- token for the guard --> G[Guard]
  G -- the guard's own token --> S[MCP server]
  P[Person] -- asks for one change --> V[Approval service]
  Q[Second person] -- approves it --> V
  G -- is this exact change approved? --> V
  G --> L[(Audit log)]
```

## Try it

```bash
pip install -e ".[mcp]"          # Python 3.11 or newer
python -m examples.plant_mcp     # synthetic plant, about two seconds
```

The expected output is in [results/mcp-guard.txt](../results/mcp-guard.txt).

## What is checked, in order

1. **The token.** It must be signed by the configured issuer, made for this guard, and not expired. The guard never passes
   the caller's token on.
2. **The user and the agent.** Both must be known, not stopped, and allowed to use this tool. An agent gets only
   what its user has too.
3. **The arguments.** A strict schema per tool.
4. **The tool itself.** Its whole definition must be the one a person approved. If one word changes, the tool stops working and
   the model never sees the new text.
5. **The values.** A user can be limited to certain records or tags.
6. **For a change: an approval.** A person asks for the exact change in the approval service. A different person approves
   it. An agent's token does not work there, so the agent cannot start this. If the approver is stopped, their approvals no longer count.
7. **Limits.** Range, step and safety-critical tags. An approval does not override them. Changes run one at a time, so
   two approved ones cannot pass the step limit together.
8. **The user and the agent, again.** A stop during steps 3 to 7 still counts.
9. **The audit log.** If the decision cannot be written, nothing runs.

The guard cannot see what the user typed or what else the agent has read. So it assumes that outside text has led to every
call. That is stricter than the library inside an agent, which can tell the two apart.

## Stop something now

```bash
interlock agents --registry registry.json --stopped stopped/          # who may do what
interlock stop agent maintenance-assistant --registry registry.json --stopped stopped/
interlock stop user olivia --registry registry.json --stopped stopped/
interlock stop everything --registry registry.json --stopped stopped/
```

`stopped/` must exist: run `mkdir stopped` when you set this up, not in an emergency. Use `allow` in place of `stop` to undo it. In the [recorded measurement](../results/mcp-guard-speed.txt), no call that began after a
stop still ran (40 rounds for each kind, everything on one computer). A call that is already at the server is not called back.

`python -m examples.plant_mcp --measure` repeats the measurement. It also shows the time the guard adds to a call.

## The audit log

Each line holds who, which agent, which tool, the decision and the reason. Free text is replaced by its length, and tokens
are never written. Each entry is signed together with the one before it, and a second file holds the signed end of the log.

```bash
INTERLOCK_AUDIT_KEY=... interlock audit audit.jsonl
```

## Why not an existing toolkit?

Microsoft's [Agent Governance Toolkit](https://github.com/microsoft/agent-governance-toolkit) has both an audit log and a check for changed
tools, so it was tried first. In the versions tested, it did not notice these cases, which matter here:

| Case | Toolkit |
|---|---|
| Signed log file: the last entry, or every entry, is removed | not noticed |
| Default log: a decision is changed from DENY to ALLOW | not noticed |
| Changed tool: the tool is registered again, or the program restarts | not noticed |

It did notice edited entries and entries removed from the middle of a signed file, and a changed description within one run.
It also does much more than these two jobs. The [trial script](../scripts/try_agent_governance_toolkit.py) and its
[output](../results/toolkit-trial.txt) name the exact versions. Interlock's own versions are small and use only Python's
standard library.

## Limits

- **An approval belongs to a person, not to one agent.** If a person uses two agents, either could use it, once.
- **The approver sees the exact change, but not the present value or the limits.** The limits are still checked.
- **Approval requests are kept in memory.** After a restart, people ask again.
- **The signing key is shared** by the guard and the approval service.
- **Putting back older copies of both audit files is not noticed**, unless you keep the line from `interlock audit` somewhere else
  and compare it with `--known-head`.
- **One guard writes one log.** Two guards need two logs, and they do not wait for each other's changes. Run one guard per plant.
- **If the audit log and the list of used approvals are both deleted**, the guard starts as if it were new. If only one is gone, it does
  not start.
- **An approval given before the kill switch was used counts again** when the switch is turned off, until it is 15 minutes old.
- **A very large answer from the server is read into memory.** Its time is limited (30 seconds), its size is not.
- **Approving a tool definition is a person's judgment.** The guard detects a change. It cannot tell that the first version was honest.
- **A server can behave differently without changing its description.** The guard cannot see that.
- **The [benchmark](FINDINGS.md) did not test this guard.** It tested the library inside an agent.
- The example issues its own test tokens. A real site uses its own sign-in service.
