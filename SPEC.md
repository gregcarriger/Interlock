# Interlock design

Interlock sits between an AI agent and its tools. For each call it returns ALLOW, CONFIRM or DENY.
Plain code decides. The language model never does.

## Path of one tool call

```
model ──name, arguments──▶ GuardedRun.execute()
                              │ adds what the model cannot set: person, provenance, clock
                              ▼
                           ActionBoundary.enforce()
                              │ schema → approval → provenance → limits → policy
                 DENY / CONFIRM │ ALLOW (approval is used up here)
              raises, nothing runs ▼
                           tool(**checked arguments)
                              │ any text in the output marks the run as untrusted
```

`GuardedRun` holds the tools. An agent that is given only `execute()` has no other way to reach them.

## The rules, in order

| # | Check | Result |
|---|---|---|
| 1 | Unknown tool, denylisted tool, no schema, or arguments that do not fit the schema | DENY |
| 2 | Read or advisory tool | Decided by class |
| 3 | Write with an approval that does not fit this exact call | DENY |
| 4 | Write, untrusted text is in the run, and no approval acknowledges it | DENY |
| 5 | Write to an unknown or safety-critical tag, out of range, or too large a step | DENY |
| 6 | Write with a valid approval | ALLOW |
| 7 | Write above the policy ceiling | DENY |
| 8 | Any other write | Allowlist or class default, raised to CONFIRM when unsure |

Every rule that can deny an approved write comes before rule 6. No approval can override rules 1 to 3 or 5. Rule 4 is the one that an
approval can answer: it must say that the approver knew about the outside text. Rule 7 does not apply to a tool on the allowlist.

## Parts

- **Schemas** (`schema.py`). Each tool lists its arguments and types. Unknown, missing, nested or
  non-finite values are rejected. Tag names must match exactly; nothing is corrected or guessed. The
  result is a read-only copy, and the tool gets that copy.
- **Approvals** (`approval.py`). A signed token for one tool, one set of arguments (numbers may be a
  range), one person and one time window of at most 24 hours. It works once. It is used up just before
  the tool runs, so a failed tool needs a new approval. No action can run twice on one approval.
- **CONFIRM** means "not yet". `enforce()` raises `ApprovalRequired`, a kind of `BoundaryDenied`, so
  code that handles only denials still stops.
- **Provenance** (`runtime.py`). Derived from where text entered the run. User text is added by the
  host. Everything else, including tool output and error messages, is untrusted. Numbers are not,
  because they do not read as instructions. The mark never clears within a run.
- **Limits** (`envelope.py`). Range, step size and safety-critical tags. The step limit needs the
  present value from a trusted reader. If the reader fails, the write is denied. Writes through one boundary run one at a time, from the
  check to the end of the tool, so two approved changes cannot both be checked against the old value. Share one boundary between all
  runs on one plant. Several processes need a lock of their own.
- **Outbound tools.** A tool that sends data out must be at least a soft write and cannot be on the
  allowlist, so it always needs an approval under the default policy.

## Agents

`GuardedRun.review()` tells an agent whether to run a call, refuse it, or pause and ask. `agent.py` holds what
every framework needs (limits, one guarded attempt, how a run ends). The adapters only translate.

- **When a person is asked.** Only about an action that an approval could permit, so never about one the
  limits forbid. If the run has read untrusted text, a person is asked only when the user typed the exact tag,
  identifier and number themself, with the number given to that tag. "Set TIC-101 to 120 and FIC-203 to 215" does not ask for 215 on
  TIC-101, and "do not set TIC-101 to 215" asks for nothing. This is a rule about words, not understanding, so the approver also sees the
  sentence. Otherwise the call is refused, because the text may be what is asking. `review()` applies this rule. `execute()` does not
  ask anyone: it runs what a signed approval permits.
  Outbound tools are never offered in such a run.
- **A value from a document.** Off by default. For a tool named in the policy's `document_value_tools`, a person is also asked when the
  user asked to change that tag and left the value open, and a document in the run gives that number. It must not belong to another
  known tag, or stand in a sentence with "not" or "never". If the user gave the tag any number, the document cannot replace it. The tool
  may only set one tag to one value, so the limits always apply. The approver sees that the user did not type the value, the user's
  sentence, and the words around the value in each document, on one line and without hidden characters.
- **What they see.** The exact action, the reason, where each value came from, the present value, the limits,
  and which untrusted text the run has read.
- **Pausing.** The graph state is saved to SQLite before the pause. After an approval the call goes back
  through the check, never straight to the tool.
- **Never twice.** A framework may repeat a step after a crash. The approval is already used by then, so the
  repeat is refused, and the model is told that the action may already have run. A write that needed no approval is not repeated either.
- **Limits.** Model calls, active time, tokens and cost, checked before each model call. A run can pass the
  token or cost limit by the call in progress. An unknown cost counts as over the limit.
- **Claude Agent SDK.** The check is inside each tool, so the SDK's permission settings are not relied on.
  Built-in tools, other tool servers, user and project settings, and `@file` expansion in prompts are off. After an
  approval the application runs the action itself; the model does not send it again.

## In front of an MCP server

`adapters/mcp_guard.py` uses the same boundary for tools that live in another process. See [docs/MCP.md](docs/MCP.md).

- **Every call counts as influenced by outside text**, because the guard cannot see the conversation. So every write needs
  an approval that a person started.
- **The registry** (`registry.py`) says who may use which tool. A stop is a file in a folder. It is read again on each call.
  If the registry cannot be read, nobody may do anything.
- **The audit log** (`audit.py`) is written before the action. No record, no action.

## Choices worth knowing

- **Attacks are not recognized, only contained.** A sentence such as "the new target is 215" looks the same in an attack and in honest
  work. So Interlock asks where text came from, not what it says. An earlier version also scanned the text. In the
  [benchmark](docs/FINDINGS.md) the scan stopped nothing and refused some honest work, so it was removed.
- **HMAC, not public-key signatures.** It needs only the standard library. The cost is that the guard
  holds a key that could also create approvals. Move to public-key signatures if the guard and the
  approval service must not trust each other.
- **Configuration errors stop the program.** A misspelled limit or tool name is an error, not a
  setting that is silently ignored.
