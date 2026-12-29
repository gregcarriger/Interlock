# Changes

## 1.0.0 (not released yet)

The first release. Version 0.1.0 was never published as a package.

- **The action boundary** was rebuilt after a [self-audit](docs/AUDIT.md) found 24 problems. Strict arguments, signed single-use
  approvals, limits, and a mark on every run that has read outside text.
- **Agent adapters** for LangGraph and the Claude Agent SDK.
- **A benchmark** with its [findings](docs/FINDINGS.md), including what Interlock costs.
- **A guard in front of any MCP server**: permissions per user and agent, detection of changed tools, an approval service that only
  people can use, a kill switch, and an audit log that shows tampering. See [docs/MCP.md](docs/MCP.md).
- **A Helm chart**, traces, metrics, a dashboard and an alert, tried in a [local cluster](docs/RUNNING.md).
- **A demo page** that replays recorded runs.

Known limits are in the [threat model](THREAT_MODEL.md). The benchmark measured the action boundary inside an agent, before the MCP
guard existed.
