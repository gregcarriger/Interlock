# Interlock design

Interlock sits between an AI agent and its tools. For each call it returns ALLOW, CONFIRM or DENY.
Plain code decides. The language model never does.

## Path of one tool call

```
model ──name, arguments──▶ GuardedRun.execute()
                              │ adds what the model cannot set: person, provenance, clock
                              ▼
                           ActionBoundary.enforce()
                              │ schema → text scan → approval → provenance → limits → policy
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
| 2 | Read or advisory tool | Decided by class. Findings in the text are reported |
| 3 | Write, and a detector failed or any injection signal was found | DENY |
| 4 | Write with an approval that does not fit this exact call | DENY |
| 5 | Write, untrusted text is in the run, and no approval acknowledges it | DENY |
| 6 | Write to an unknown or safety-critical tag, out of range, or too large a step | DENY |
| 7 | Write with a valid approval | ALLOW |
| 8 | Write above the policy ceiling | DENY |
| 9 | Any other write | Allowlist or class default, raised to CONFIRM when unsure |

Every rule that can deny an approved write comes before rule 7. No approval can override 1 to 6.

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
  because they cannot carry instructions. The mark never clears within a run.
- **Limits** (`envelope.py`). Range, step size and safety-critical tags. The step limit needs the
  present value from a trusted reader. If the reader fails, the write is denied.
- **Text scan** (`engine.py`). Pattern rules, decoding and an optional similarity check. It can stop a
  write but never permits one. It has known misses and false alarms.
- **Outbound tools.** A tool that sends data out must be at least a soft write and cannot be on the
  allowlist, so it always needs an approval under the default policy.

## Choices worth knowing

- **Asking for an action is not an attack.** Text such as "set the setpoint to 180" is what a real
  request looks like. Without an approval it means CONFIRM at most. Signs of injection, such as
  a forged system message, always deny a write.
- **HMAC, not public-key signatures.** It needs only the standard library. The cost is that the guard
  holds a key that could also create approvals. Move to public-key signatures if the guard and the
  approval service must not trust each other.
- **Configuration errors stop the program.** A misspelled limit or tool name is an error, not a
  setting that is silently ignored.
