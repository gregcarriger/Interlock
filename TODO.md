# Roadmap

- [x] **Audit and fix.** See [docs/AUDIT.md](docs/AUDIT.md).
- [x] **One guarded agent.** A synthetic maintenance assistant that pauses for approval and resumes safely.
- [x] **A better benchmark.** Whole tasks, held-out cases (English only for now), attacks stopped *and* normal work completed.
  See [docs/FINDINGS.md](docs/FINDINGS.md). Still open: an existing detection tool to compare with.
- [x] **A demo page.** Recorded runs, with the control off and on. See `docs/index.html`.
- [x] **MCP and agent identity.** Per-user permissions, revocation and an audit log. See [docs/MCP.md](docs/MCP.md).
- [ ] **Deployment and monitoring.** Traces, alerts and failure tests.

## Known issues
- After untrusted text is read, normal changes are refused unless the user typed the exact target and value.
- A long text that cannot be fully decoded blocks every later write in that run.
- The decoding step turns digits into letters, so a tag such as `TIC-101` can cause a duplicate finding that is
  wrongly labeled as obfuscation. The decision does not change.
- The behavior thresholds in the log scanner are guesses. They have not been tuned on real traffic.

## Rules
- Synthetic data only. No real plant data, systems or configurations.
- Every number in the README comes from a file in `results/`.
