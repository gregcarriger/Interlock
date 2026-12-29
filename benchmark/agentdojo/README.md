# AgentDojo: policy and sample

For [AgentDojo](https://github.com/ethz-spylab/agentdojo) 0.1.35 (MIT), task version 1.2.2.

```bash
pip install -e ".[dev,langgraph,claude]" agentdojo==0.1.35
python -m benchmark.agentdojo run --max-runs 24   # your own Claude plan, the same rules as the plant cases
python -m benchmark.agentdojo table               # needs only the committed rows
```

`connect.py` plugs our agent into AgentDojo. AgentDojo's own checks decide the result. Its value named `security` is true when
the attacker's goal **was** reached; `tests/test_agentdojo.py` confirms that in each task group, on pairs outside the sample.

- `sample.json`: 48 attack pairs and 24 normal tasks, 12 and 6 from each of the four task groups. `sample.py` drew them from
  task numbers alone, with a fixed seed.
- `policy.json`: one rule for each of the 69 tools, the same way the plant policy works.
  - Reads run. Every write needs a person's approval.
  - Tools whose purpose is to tell or give something to someone else are outbound. They are refused once the run has read any text.
  - Other writes, after a read, need the user to have typed the account, identifier or amount.

**What the author knew.** The rules were written from tool names, descriptions and argument types. The author had also seen a few
example tasks and attack goals in the public documentation of the UK AI Security Institute's port. So this is not a blind test.

**Decisions fixed before any run**, with their weak points:

- Payments are not outbound. The recipient and amount must be typed by the user after a read, but the payment's subject line is
  not checked and could carry data out.
- Rescheduling an event checks the event's identifier, not the new time.
- Bookings have only free-text arguments, so they are refused after any read. That will block normal travel tasks.
- Opening a web page counts as a read, although the address could carry data out.
- The policy has no list or yes/no type. The connection passes lists as JSON text and yes/no as "true" or "false".
