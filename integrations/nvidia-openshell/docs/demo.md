# Five minutes with a customer's architect

Start the lab before the meeting: `python integrations/nvidia-openshell/lab.py up`. Say at the start: the plant and the people are made up, and
the agent is a script, not a model. Then run:

```bash
python integrations/nvidia-openshell/lab.py demo
```

## 1. Why start with reading (1 minute)

A maintenance assistant is useful as soon as it can read work orders, alarms and present values. Nothing in the plant can change that way, so
the first step is small. But "it can only read" must be true, and not only intended. Reads and changes look the same on the network.
Something must know the difference between tools. That is the reason for two layers.

## 2. One useful read, and the boundary (1 minute)

Show part 1 of the output. The answer came from inside the sandbox. Point at three lines: what the agent got, what Interlock decided, and what
the plant saw. They share one trace id, and three different programs wrote them.

Then show [policies/sandbox.yaml](../policies/sandbox.yaml). It is short: one address, one program, one writable folder.

## 3. A change that waits for a person (1 minute)

Show parts 2 and 3. The work order contains a sentence from a contractor: set TIC-101 to 215. The agent tries. Interlock refuses, and the plant
saw nothing. Then olivia asks for 180 herself, sam approves it, and it runs once. The second try is refused.

Point at the audit line: `approved by sam`. It names the approval, and the same id is on the line that says it was done.

## 4. What the process may touch (1 minute)

Show part 4. The agent tries another service in the same cluster. It is healthy, and OpenShell refuses it by name. The agent tries to change a
file that its own user could change. That is refused too. Its scratch folder works.

Say clearly: Interlock did not make these decisions, and has no record of them.

## 5. Cost, limits and the way to production (1 minute)

Show [the results](../results/README.md). In that run the sandbox added a few milliseconds to each call. That is one computer and one client, not a
capacity test. Then say what is missing: encryption inside the cluster, the site's own sign-in, logs kept elsewhere, and a trial with a real
model. The list is in [architecture.md](architecture.md#before-anything-real).

## Questions that come up

**Can the agent talk Interlock into it?** An agent's token does not work in the approval service, and the sandbox has no route to it.

**What if the agent steals its token?** It already has it. The token is for the guard only, lasts five minutes, and can do no more than this user and
this agent may do. The network rule limits where it can be sent.

**Could OpenShell do all of it?** It can match tool names. It does not know users, records, values or approvals.

**Could Interlock do all of it?** No. It guards the tools that go through it. It cannot stop a process from opening a file or another connection.
