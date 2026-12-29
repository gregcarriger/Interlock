# Running it in a local cluster

This runs the [MCP guard](MCP.md), its approval service and a synthetic plant in Kubernetes **on your own computer**. It costs
nothing. It has never run in a cloud or at a real site.

You need Docker, [kind](https://kind.sigs.k8s.io/), kubectl and helm. The first run downloads about 1.5 GB.

```bash
pip install -e ".[mcp]"
python deploy/local/run.py up       # a new cluster called interlock-local
python deploy/local/run.py check    # attacks and failures
python deploy/local/run.py down     # deletes that cluster and nothing else
```

`up` uses its own kubectl settings in `.local-run/`. Yours are not touched. It prints how to open the dashboard.

## What was shown

The full output, with date, commit and versions, is in [results/local-run.txt](../results/local-run.txt).

| Failure | A change | A read |
|---|---|---|
| Approval service down | refused | still works |
| Approval service too slow | refused (tested outside the cluster) | still works |
| Disk for the audit log full | refused | refused too |
| Model so slow that the approval runs out | refused (tested outside the cluster) | still works |
| Monitoring down | not tried | still works |
| Guard restarted | the audit log is still whole | still works |

"Refused" was checked in the plant: its value did not change.

The agent's pod could not reach the plant or the approval service. Only the guard can reach the plant.

## What you can watch

![Dashboard with denied changes, the alert and recent tool calls](assets/dashboard.png)

- **Traces.** One span per tool call, named as in the [OpenTelemetry conventions for MCP](https://github.com/open-telemetry/semantic-conventions-genai/tree/main/docs/mcp), which
  are still in development. Each has the decision and its reason.
- **Metrics.** `interlock.decisions` counts decisions. `interlock.check.duration` is the time the guard adds.
- **An alert** when five or more changes are denied within five minutes. It shows in Grafana. To get a message, add a contact point.

Traces and metrics hold no person, argument or free text. Those are in the audit log only.

## How it is locked down

- Every pod in the `interlock` namespace runs under Kubernetes' `restricted` rules: no root, no extra rights. The file system
  is read-only, except for the volumes.
- Network policies refuse every connection that is not listed in the [chart](../deploy/chart/templates/network.yaml).
- Each pod gets only the secrets it needs.

## Before you use the chart for anything real

- **Traffic inside the cluster is not encrypted.** Add TLS, for example with a service mesh.
- **Network policies need a network plugin that enforces them.** The check above shows that this one does.
- **There is one guard**, because one guard writes one audit log. While it restarts, nobody can use the tools.
- **Use your own sign-in service.** The local run makes its own test tokens.
- **Keep the signed end of the audit log somewhere else.** See [the limits](MCP.md#limits).
- **The monitoring container is for development.** It runs as root, in its own namespace.
- Emergency stop: `kubectl -n interlock exec deploy/guard -- interlock stop everything --registry /config/registry.json --stopped /stopped`.
