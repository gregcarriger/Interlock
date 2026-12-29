# Interlock

Checks each action of an AI agent before it happens: allow it, ask a person, or deny it. Plain code decides, never the language
model. The core has no dependencies.

An agent that reads documents can be steered by what is written in them. Once outside text has entered a run, Interlock only
permits a change that the user typed and a person approved.

It has a price: it refuses useful work too. It is a research project on synthetic data, and has not been deployed or
independently reviewed. Read the [results, costs and limits](https://github.com/gregcarriger/Interlock#readme) first.

```bash
pip install interlock-ot
interlock guard --tool set_setpoint --args '{"tag":"TIC-101","value":2500}' --provenance operator
```

Extras: `langgraph`, `claude`, `mcp` (a guard in front of an MCP server) and `telemetry`.
