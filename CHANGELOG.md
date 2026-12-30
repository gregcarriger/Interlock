# Changes

## 1.0.0 (not released yet)

The first release. Version 0.1.0 was never published as a package.

- **The action boundary** was rebuilt after a [self-audit](docs/AUDIT.md) found 24 problems. Strict arguments, signed single-use
  approvals, limits, and a mark on every run that has read outside text.
- **Agent adapters** for LangGraph and the Claude Agent SDK.
- **A benchmark** with its [findings](docs/FINDINGS.md), including what Interlock costs.
- **A guard in front of any MCP server**: permissions per user and agent, detection of changed tools, an approval service that only
  people can use, a kill switch, and an audit log that shows tampering. See [docs/MCP.md](docs/MCP.md).
- **The text scan was removed**, with the similarity check, the outside detectors, the log scanner and the red-team tool that were built around
  it. In the benchmark it stopped none of the 24 scripted attacks, and refused 6 actions only because the text was long. What this changes: outside text still blocks a
  write unless the approver was told about it, but its wording no longer matters. A tool on the allowlist runs without asking, also when the
  user's text looks like an attack. The setting `block_writes_on_injection` and the commands `check`, `eval`, `redteam` and `scan` are gone.
- **Fixes after a review** by several AI agents, which is not an independent review. The main one: two approved changes sent at the same
  moment could together pass the step limit, in the library and in the guard. Also: when a user has "typed" a change is judged more strictly
  and the approver sees the sentence, a stopped approver's approvals no longer count, and only known people can ask for one. The
  benchmark was run before these changes.
- **A person can decide about a value from a document**, if the policy names the tool in `document_value_tools`. They see the document's own
  words. Off by default, and not benchmarked. The source of a tool's output now also names the document, such as
  `output of get_workorder WO-4503`.
- **A Helm chart**, traces, metrics, a dashboard and an alert, tried in a [local cluster](docs/RUNNING.md).
- **A demo page** that replays recorded runs.

Known limits are in the [threat model](THREAT_MODEL.md). The benchmark measured the action boundary inside an agent, before the MCP
guard existed.
