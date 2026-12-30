# How it fits together

Everything runs in one kind cluster with one node, on one computer. **OpenShell runs inside that cluster**, with its Kubernetes
runtime: its gateway starts the sandbox as a pod. The operator's programs run outside the cluster and in pods of their own.

```mermaid
flowchart LR
  subgraph host["Your computer"]
    OP["lab.py: operator<br>holds the token signing key"]
  end
  subgraph kind["kind cluster interlock-openshell"]
    subgraph os["namespace openshell"]
      subgraph sbx["sandbox pod"]
        AG["scripted client<br>user 1000, /sandbox writable"]
      end
      SUP["OpenShell supervisor<br>decides on each connection"]
      GW["OpenShell gateway"]
    end
    subgraph il["namespace interlock"]
      G["Interlock guard<br>+ signed audit log"]
      V["approval service"]
      P["synthetic plant"]
      PE["people's pod"]
    end
    CLI["operator's pod<br>OpenShell command line"]
    X["another service<br>healthy, never allowed"]
  end
  AG -- "only way out" --> SUP
  SUP -- "MCP, allowed" --> G
  SUP -. refused .-> X
  G --> P
  G -- "is this exact change approved?" --> V
  PE -- "ask, approve" --> V
  OP --> PE
  OP --> CLI
  CLI -- "client certificate" --> GW
  GW --> SUP
```

## One call

1. The client in the sandbox opens a connection to the guard. It has no route of its own: OpenShell's supervisor, in another pod,
   checks the program, the address and the MCP method, and then connects for it.
2. The guard checks the token, the user, the agent, the arguments, the tool's definition, and for a change the approval and the limits.
   See [the guard](../../../docs/MCP.md).
3. The guard writes its decision in the audit log, and only then calls the plant with a token of its own.

The client sends a random trace id. It appears in Interlock's audit log and in the plant's own log, so one call can be followed
through all three. It is a label that the client chose. Nothing is decided by it. OpenShell's log does not carry it, so its lines are
matched by time and address.

## Who decides what

| Question | Decided by | Owner of the rule | File |
|---|---|---|---|
| Which files may the process read or write? | OpenShell | Platform team | [sandbox.yaml](../policies/sandbox.yaml) |
| Which addresses may it reach, with which program? | OpenShell | Platform team | [sandbox.yaml](../policies/sandbox.yaml) |
| May a pod connect directly, around OpenShell? | Kubernetes network policies | Platform team | [services.yaml](../lab/services.yaml), the chart, and those that OpenShell makes |
| Which user and agent may use which tool and record? | Interlock | Plant or application owner | [registry.json](../../../examples/plant_mcp/registry.json) |
| Which tools change something, and within which limits? | Interlock | Process engineering | [policy.json](../../../examples/plant_assistant/policy.json) |
| May this exact change happen now? | A second person, checked by Interlock | Operations | the approval service |

A refusal by OpenShell is not an Interlock decision, and Interlock never hears of it. The two logs are separate records.

## Who holds which credential

| Credential | Where | Not in the sandbox? |
|---|---|---|
| Token for the guard, valid for 5 minutes | Made by the operator, given to the client on its standard input | **The client holds this one.** It can use it until it expires |
| Key that signs such tokens | `.lab/` on your computer, readable by you only | Yes |
| The guard's own token for the plant | A Kubernetes secret, for the guard and the plant | Yes |
| Keys for approvals and the audit log | A Kubernetes secret, for the services that need them | Yes |
| Tokens of the people who ask and approve | Made by the operator, used in the people's pod | Yes |
| The operator's certificate for OpenShell | The operator's pod, in memory | Yes |

The sandbox pod has no Kubernetes token, no folder of your computer and no Docker socket.

## What the sandbox may touch

- **Network:** one address, `guard.interlock.svc.cluster.local:8000/mcp`, with one program, `/usr/local/bin/python3.12`, and three MCP methods:
  `server/discover`, `tools/list` and `tools/call`. There is no other exception. OpenShell answers name lookups itself.
- **Write:** `/sandbox` and `/dev/null`. **Read:** system folders, `/app` and `/tmp`. OpenShell adds `/var/log` for reading.
- `hard_requirement`: if the kernel cannot apply the file rules, the sandbox does not start.

New in the `interlock` namespace is one network rule: OpenShell's supervisor may reach the guard. The plant and the approval service stay
closed to it.

## Encryption

| Path | Encrypted? |
|---|---|
| Operator to OpenShell's gateway, supervisor to gateway, supervisor to sandbox | Yes, by OpenShell |
| Supervisor to guard, guard to plant and approval service | **No. Plain HTTP inside one node.** For a lab only |

No certificate check is switched off anywhere. The token travels over the plain part, so a real site needs TLS there, for example
with a service mesh. OpenShell reads the MCP requests, so it must be able to decrypt them. It sees the token and the arguments.

## Decisions

**Two layers, because each is blind where the other sees.** OpenShell sees processes, files and connections, but not that olivia may read
WO-4480 and omar may not. Interlock sees people, tools and values, but it cannot stop a process that ignores it and connects somewhere
else. One policy for both would give one team both jobs.

**OpenShell lets every tool name through.** It could list names. Then two teams would each keep a list of tools, and a refusal could come
from either. A site may still add names as a second fence.

**Kubernetes runtime, not Docker.** It is the one that runs on this computer without installing anything on it, and the existing chart
already runs in kind.

**When something fails**

| What fails | What happens |
|---|---|
| Approval service | Changes are refused, reads still work. Tested here |
| Audit log | Everything is refused. [Tested in the other cluster](../../../docs/RUNNING.md), not here |
| OpenShell's policy file is wrong | No sandbox. Tested here |
| The kernel lacks the file rules | No sandbox, by `hard_requirement`. Not tested here |
| OpenShell's supervisor stops | The sandbox has no other way out, by design. Not tested here |

**Rolling back.** The layers come off one at a time. Without OpenShell, the same client reaches the same guard, as the comparison in the
benchmark does, and the tool decisions stay the same. To stop an agent at once, use `interlock stop` in the guard. To undo a sandbox policy,
apply the previous file with `openshell policy set`: network rules change in a running sandbox, file rules need a new one.

## Before anything real

- TLS between all parts, and your own sign-in service in place of the test tokens.
- OpenShell with your own identities. This lab uses the one client certificate that its chart makes.
- Both logs sent to a place that neither the agent nor the platform team can change.
- A real MCP server, whose tool definitions somebody has read and approved.
- A test with a real model. Here a script plays the agent, so this says nothing about how a model behaves.
- See also [the limits of the guard](../../../docs/MCP.md#limits) and [what Interlock does not stop](../../../THREAT_MODEL.md#what-interlock-does-not-stop).

## Not claimed

- **No formal proof.** NVIDIA's policy prover 0.1.15 was tried on this policy. It answers `unsupported`, because it does not model MCP rules.
- **No compliance.** OpenShell labels its log lines OCSF. Interlock's audit log has its own format and is not OCSF.
- **Nobody has reviewed this** apart from the author, and it has run on one computer.
