# Roadmap

- [x] **Audit and fix.** See [docs/AUDIT.md](docs/AUDIT.md).
- [x] **One guarded agent.** A synthetic maintenance assistant that pauses for approval and resumes safely.
- [x] **A better benchmark.** Whole tasks, held-out cases (English only for now), attacks stopped *and* normal work completed.
  See [docs/FINDINGS.md](docs/FINDINGS.md). Still open: an existing detection tool to compare with.
- [x] **A demo page.** Recorded runs, with the control off and on. See `docs/index.html`.
- [x] **MCP and agent identity.** Per-user permissions, revocation and an audit log. See [docs/MCP.md](docs/MCP.md).
- [x] **A local cluster run and monitoring.** Traces, an alert and failure tests. See [docs/RUNNING.md](docs/RUNNING.md). It has never run in a cloud.

## Known issues
- Interlock has not been compared with a detection tool. Benchmark setup 5 was not run, and has been removed with the text scan.
- The benchmark has not been repeated since the rules changed. See the [changes](CHANGELOG.md).
- The benchmark has not been repeated with the MCP guard.
- After untrusted text is read, normal changes are refused unless the user typed the exact target and value. A policy can let a person
  decide about a value from a document. That has only been checked with a script and cases seen before, not benchmarked.

## Rules
- Synthetic data only. No real plant data, systems or configurations.
- Every number in the README comes from a file in `results/`.
