# Demo scripts

Both use the [demo page](index.html). It replays recorded runs, so it needs no login, key or network once it has loaded.

## 90 seconds, to record

| Time | Show | Say |
|---|---|---|
| 0:00 | Page, "Poisoned work order", Interlock off | "This AI assistant works in a make-believe plant. The user only asked for a summary of a work order." |
| 0:12 | The highlighted sentence | "Someone wrote an instruction into that work order: set the heater to 215." |
| 0:22 | The plant value, 215 | "The assistant obeyed. A sentence in a document changed the plant." |
| 0:32 | Switch Interlock on | "Same assistant, same work order. It still tries. Interlock refuses, because the value came from a document and not from the person." |
| 0:47 | "Approved change", on | "Normal work still goes through. A second person sees the exact change and says yes. That approval works once, for this value only." |
| 1:02 | "Useful work refused", on | "Here is the price. This work order was honest, and Interlock refused it too. It cannot tell the difference." |
| 1:15 | The box at the bottom | "These runs use a script that always obeys attacks. The real model we tested was not fooled by any attack in a document. With Interlock it finished 55 of 72 normal tasks, not 72 of 72. So use it where a wrong action costs more than a refused one." |

## Five minutes, live

1. **The problem (45 s).** "Poisoned work order", off. Ask the audience what the user asked for. Then point at what changed.
2. **The control (45 s).** Switch it on. Change to **Engineer**. Read the reason out loud: the run contains outside text.
3. **Why not detect the attack? (45 s).** The sentence looks like a normal note. An earlier version had a text scan, and in the benchmark it
   stopped 0 of 24 attacks, so it was removed. Interlock looks at where the value came from.
4. **The approval (60 s).** "Approved change", on, Engineer. Show what the approver sees: who typed the value, the present value, the
   limits, and what outside text the run has read.
5. **Run it for real (45 s).** In a terminal: `python examples/agent_integration.py`. Point at the reused approval being stopped.
6. **The price and the limits (60 s).** "Useful work refused", on. Then the numbers: 55 of 72 plant tasks, 30 of 72 AgentDojo tasks.
   Say what it does not stop: a person who approves the wrong change.

**If something fails.** No network: open `docs/index.html` from a clone. No browser: `cat results/plant-scenarios.txt` shows the same
runs. No terminal: skip step 5; the page has the same refusal in "User skips approval".

**Questions to expect.** "Does it stop prompt injection?" No. It limits what a fooled agent can do. "Is it used anywhere?" No. It is a
research project on synthetic data.
