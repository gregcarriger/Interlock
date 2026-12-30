# Interlock with NVIDIA OpenShell

Can an assistant read a plant work order while one layer limits what its process can reach, and another decides which tools
it may use? This lab shows it on one computer, with a synthetic plant. It needs no GPU, no paid service and no cloud.

- **NVIDIA OpenShell** runs the agent's process in a sandbox. It decides which files and network addresses that process may touch.
- **Interlock** stands in front of the plant's tools. It decides which user and agent may use which tool, on which record, and
  whether a second person approved this exact change.

The agent is a **scripted client. There is no language model here.** OpenShell itself is the real one, version 0.1.15.

> **HTTP rules cannot make MCP tools read-only.** Reading a work order and changing a setpoint are both a `POST` to the same
> address. OpenShell 0.1.15 can also look inside MCP requests and match tool *names*, but not arguments, users or approvals. So
> the sandbox policy here lets every tool name through to one address, and Interlock makes every decision about tools.

## Try it

You need Docker 28 or newer on a Linux x86_64 engine (Docker Desktop on an Intel Mac was used), with 6 GiB of memory,
[kind](https://kind.sigs.k8s.io/), kubectl, helm, git and Python 3.11 or newer. The first start downloads about 2 GB.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[mcp]"
python integrations/nvidia-openshell/lab.py doctor      # changes nothing
python integrations/nvidia-openshell/lab.py up          # a new cluster called interlock-openshell
python integrations/nvidia-openshell/lab.py demo        # the walkthrough, under a minute
python integrations/nvidia-openshell/lab.py test        # the acceptance tests, about a minute and a half
python integrations/nvidia-openshell/lab.py benchmark   # under a minute
python integrations/nvidia-openshell/lab.py status
python integrations/nvidia-openshell/lab.py down        # deletes that cluster and nothing else
```

Every command exits with 0 if all is well, 1 if something failed, and 2 if it could not be checked. Without a running lab,
`test` says UNVERIFIED and exits with 2. It never falls back to a simulation.

`up` keeps its kubectl settings, keys and downloads in `.lab/`, which Git ignores. Yours are not touched. `up` and `down` refuse
to touch a cluster of that name that they did not make.

## What was shown

See [the results](results/README.md), and the [five-minute walkthrough](docs/demo.md).

## Where things are

| | |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Boundaries, credentials, who decides what, and why |
| [policies/sandbox.yaml](policies/sandbox.yaml) | What the agent's process may touch |
| [client/agent.py](client/agent.py) | The scripted client in the sandbox. It knows nothing of Interlock |
| [lab/services.yaml](lab/services.yaml) | The plant, the approvers' pod, and the one new network rule |
| [scripts/acceptance.py](scripts/acceptance.py) | The acceptance tests |
| [versions.json](versions.json) | Exact versions and checksums of everything that is downloaded |

The chart in [deploy/chart](../../deploy/chart) and Interlock itself are used unchanged.

## Tests without OpenShell

```bash
pip install -e ".[dev,mcp]"
pytest -q integrations/nvidia-openshell/tests
```

These run the client against the real guard, and check the files of the lab. **They show nothing about what OpenShell enforces.**
Only `lab.py test` does.

## Versions

OpenShell 0.1.15 with its Kubernetes runtime, Agent Sandbox controller 1.0.15, Kubernetes 1.36.1 in kind. Written from the
documentation of that version:
[support matrix](https://docs.nvidia.com/openshell/v0.1.15/about/support-matrix),
[Kubernetes setup](https://docs.nvidia.com/openshell/v0.1.15/kubernetes/setup),
[runtimes](https://docs.nvidia.com/openshell/v0.1.15/how-it-works/sandboxes/runtimes),
[policy schema](https://docs.nvidia.com/openshell/v0.1.15/how-it-works/policies/schema),
[network rules](https://docs.nvidia.com/openshell/v0.1.15/how-it-works/policies/network-rules).

**About Intel Macs.** NVIDIA does not list them as a host, and publishes no command line for them. This lab installs nothing of
OpenShell on the Mac. Its published `linux/amd64` images run as pods in the cluster, and its command line runs in a pod too. The
kernel that enforces the file rules is the one in Docker's Linux. That worked, but it is not a setup NVIDIA says it supports.
arm64 has not been tried, and `doctor` refuses it.

## When something goes wrong

| What you see | What to do |
|---|---|
| `doctor` says MISSING | Install or start what it names. It exits with 2 until then |
| `is not the pinned file` | The download broke off, or the file is not the expected one. Run `up` again. Do not change the checksum to make it pass |
| `exists, and this lab did not make it` | You have another cluster with this name. Remove it yourself if you no longer need it |
| Pods stay `Pending` | Docker has too little memory. Stop other clusters, or give it more |
| A sandbox stays in `Provisioning` | `KUBECONFIG=integrations/nvidia-openshell/.lab/kubeconfig kubectl -n openshell get events` |
| Anything else | `down`, then `up`. Nothing in the lab is worth keeping |
