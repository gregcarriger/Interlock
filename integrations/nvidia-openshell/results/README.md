# Results

The last run of each, on 2026-12-30, against OpenShell 0.1.15 itself and not a stand-in. All data is synthetic.
These results belong to this integration only. They are separate from Interlock's own benchmarks.

| | |
|---|---|
| Interlock | commit `afc550c`, plus this folder, which was not committed yet |
| OpenShell | 0.1.15, Kubernetes runtime |
| Kubernetes | v1.36.1, one kind cluster with one node |
| Host | Docker Desktop (Engine 29.8.0) on an Intel Mac, x86_64, Linux 7.0.12-linuxkit, 12 CPUs, 7.8 GiB |

NVIDIA does not list Intel Macs as a host. OpenShell ran in Linux pods, and passing here is not NVIDIA support.

## Acceptance

**13 of 13 passed**, 0 failed, 0 skipped, 0 unverified, in 89 seconds.
The lab had just been removed and started again. The evidence for each case is in [acceptance.json](acceptance.json).

| Case | Result | Decided by |
|---|---|---|
| Authorized asset read | PASS | Interlock |
| User lacks permission | PASS | Interlock |
| Agent lacks permission | PASS | Interlock |
| Change awaits approval | PASS | Interlock |
| Exact approved change | PASS | Interlock |
| Workspace write | PASS | OpenShell (allowed) |
| Protected fixture write | PASS | OpenShell, file rules |
| Approved network destination | PASS | OpenShell (allowed), then Interlock |
| Unapproved lab destination | PASS | OpenShell |
| Around the supervisor | PASS | Kubernetes NetworkPolicy |
| Invalid policy | PASS | OpenShell |
| Approval service unavailable | PASS | Interlock |
| Audit output | PASS | Interlock |

For the protected file, OpenShell's log does not show the refusal itself. The evidence is that the write failed with `EACCES`,
and that the same write succeeded without OpenShell and in a sandbox whose policy allows it.

Earlier runs, on a first cluster the same day: 11 of 13, then 10 of 13, then 13 of 13. The failures were mistakes in the tests:
one counted Kubernetes health checks as arrivals, and two read OpenShell log lines that are not there or had already scrolled out.
No policy was loosened to make a case pass.

## Time for each call

The same tool call (`read_tag`) through Interlock, from a pod outside OpenShell and from the OpenShell sandbox.
There were 5 rounds of 20 timed calls for each side, after 5 warm-up calls. The sides alternated.

| | Good | Wrongly refused | Errors | Median | p95 | Slowest |
|---|---|---|---|---|---|---|
| A, outside OpenShell | 100 of 100 | 0 | 0 | 58.0 ms | 61.6 ms | 63.0 ms |
| B, inside OpenShell | 100 of 100 | 0 | 0 | 63.3 ms | 74.6 ms | 135.9 ms |

The medians differ by **5.3 ms**. Starting the client took 1.27 s outside and 1.49 s in the sandbox.
The raw summary is in [benchmark.json](benchmark.json).

An earlier run on the first cluster gave a difference of 5.6 ms.

This is one computer and one client at a time, so it is not a capacity test. The difference covers the whole path through
OpenShell's supervisor, which also inspects each MCP request. It does not say which part takes the time.

## Not tested

- A real language model. The client is a script that makes fixed calls.
- Arm computers, a Linux host without Docker Desktop, more than one node, and OpenShell's other runtimes.
- A kernel without Landlock, a supervisor that stops during a call, and a full audit disk.
- Encryption between the supervisor, Interlock and the plant. It is plain HTTP in this lab.
- OpenShell's policy prover on the full policy. Version 0.1.15 answers `unsupported` for MCP rules, so nothing here is formally verified.
