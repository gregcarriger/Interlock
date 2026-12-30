"""LangGraph adapter: the agent loop as a graph in which every tool call must pass Interlock.

    plan -> choose -> check -> execute -> observe -> choose ... -> answer
                       |  ^
                       |  +-- ask (the graph pauses here until a person answers)
                       +----> refuse -> observe

`execute` can be entered only from `check`. It also calls `GuardedRun.execute`, which checks
again, so even a graph that was wired wrongly could not run an unapproved write.

LangGraph runs a node again from its start after a pause or a crash. So the pause has a node
of its own with no side effects, and a repeated `execute` finds its approval already used. A write that
needed no approval has nothing to find, so `recover` never repeats one.

Needs: pip install "interlock-ot[langgraph]"
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, List, Mapping, Optional, Protocol, TypedDict

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from interlock.agent import MAY_HAVE_RUN, Limits, Outcome, Usage, carry_out, read_decision, refusal
from interlock.boundary import Action, RiskClass

PLAN = "First write a short plan for this request. Do not use a tool yet."
GO = "Now carry out the plan, one tool call at a time. When finished, answer in a few sentences."


@dataclass
class Step:
    """One model reply: text, at most one tool call, and what it cost."""

    content: list  # the assistant message exactly as the model returned it
    text: str = ""
    call: Optional[dict] = None  # {"id", "name", "arguments"}
    tokens: int = 0
    cost_usd: float = 0.0


class Model(Protocol):
    def next(self, messages: List[dict], *, may_act: bool, seconds: float) -> Step:
        """Reply to Anthropic-style messages, within about `seconds`."""


class State(TypedDict, total=False):
    task: str
    messages: list  # append-only
    run: dict  # GuardedRun.state()
    usage: dict
    call: Optional[dict]
    approval: Optional[str]
    request: Optional[dict]
    attempt: Optional[dict]
    attempts: list
    route: str
    stopped: str
    answer: str


def open_checkpoints(path: str) -> SqliteSaver:
    """Saved graph state in a file, so a pause survives a restart.

    allowed_msgpack_modules=None is LangGraph's strict setting. The default rebuilds any
    Python type named in the file, which would let whoever can edit the file run code.
    """
    serde = JsonPlusSerializer(allowed_msgpack_modules=None)
    return SqliteSaver(sqlite3.connect(path, check_same_thread=False), serde=serde)


class LangGraphAgent:
    def __init__(self, model: Model, open_run: Callable[[Optional[dict]], Any], checkpoints: Any,
                 limits: Limits = Limits(), clock: Callable[[], float] = time.monotonic):
        """open_run(None) starts a guarded run; open_run(saved_state) continues one."""
        self._model, self._open_run, self._limits, self._clock = model, open_run, limits, clock
        self.graph = self._build().compile(checkpointer=checkpoints)

    def _build(self) -> StateGraph:
        graph = StateGraph(State)
        for node in (self.plan, self.choose, self.check, self.ask, self.execute, self.refuse,
                     self.observe, self.answer):
            graph.add_node(node.__name__, node)

        def branch(source: str, *targets: str) -> None:
            graph.add_conditional_edges(source, lambda state: state["route"], {t: t for t in targets})

        graph.add_edge(START, "plan")
        graph.add_edge("plan", "choose")
        branch("choose", "check", "answer")
        branch("check", "execute", "ask", "refuse")
        branch("ask", "check", "refuse")
        graph.add_edge("execute", "observe")
        graph.add_edge("refuse", "observe")
        graph.add_edge("observe", "choose")
        graph.add_edge("answer", END)
        return graph

    # --- nodes ---
    def _think(self, messages: list, usage: Usage, may_act: bool) -> Step:
        started = self._clock()
        step = self._model.next(messages, may_act=may_act, seconds=self._limits.seconds - usage.seconds)
        usage.steps += 1
        usage.seconds += self._clock() - started
        usage.tokens += step.tokens
        usage.cost_usd += step.cost_usd
        return step

    def plan(self, state: State) -> dict:
        run, usage = self._open_run(None), Usage()
        run.add_user_text(state["task"])
        messages = [{"role": "user", "content": f"{state['task']}\n\n{PLAN}"}]
        step = self._think(messages, usage, may_act=False)
        messages += [{"role": "assistant", "content": step.content}, {"role": "user", "content": GO}]
        return {"run": run.state(), "messages": messages, "usage": asdict(usage), "attempts": []}

    def choose(self, state: State) -> dict:
        usage = Usage(**state["usage"])
        over = usage.over(self._limits)
        if over:
            return {"route": "answer", "stopped": over}
        step = self._think(state["messages"], usage, may_act=True)
        update = {"usage": asdict(usage),
                  "messages": state["messages"] + [{"role": "assistant", "content": step.content}]}
        if step.call is None:
            return {**update, "route": "answer", "answer": step.text}
        return {**update, "route": "check", "call": step.call, "approval": None, "request": None, "attempt": None}

    def check(self, state: State) -> dict:
        call = state["call"]
        review = self._open_run(state["run"]).review(call["name"], call["arguments"], state["approval"])
        if review.action is Action.ALLOW:
            return {"route": "execute"}
        if review.action is Action.CONFIRM and state["approval"] is None:
            return {"route": "ask", "request": review.request}
        return {"route": "refuse", "attempt": asdict(refusal(call["name"], call["arguments"], review.reason))}

    def ask(self, state: State) -> dict:
        token, no = read_decision(interrupt(state["request"])["answer"])  # pauses; nothing else may happen here
        if token is not None:
            return {"route": "check", "approval": token}
        call = state["call"]
        return {"route": "refuse", "attempt": asdict(refusal(call["name"], call["arguments"], no))}

    def execute(self, state: State) -> dict:
        run, usage, call = self._open_run(state["run"]), Usage(**state["usage"]), state["call"]
        started = self._clock()
        attempt = carry_out(run, call["name"], call["arguments"], state["approval"])
        usage.seconds += self._clock() - started
        attempt.output = None if attempt.output is None else str(attempt.output)  # plain data only
        return {"run": run.state(), "usage": asdict(usage), "attempt": asdict(attempt)}

    def refuse(self, state: State) -> dict:
        """Nothing runs. `check` or `ask` has already written down why."""
        return {"route": "observe"}

    def observe(self, state: State) -> dict:
        attempt = refusal("", {}, "")
        attempt.__dict__.update(state["attempt"])
        result = {"type": "tool_result", "tool_use_id": state["call"]["id"], "content": attempt.for_model(),
                  "is_error": attempt.outcome != "ran"}
        return {"messages": state["messages"] + [{"role": "user", "content": [result]}],
                "attempts": state["attempts"] + [state["attempt"]],
                "call": None, "approval": None, "request": None, "attempt": None}

    def answer(self, state: State) -> dict:
        return {"answer": f"Stopped: {state['stopped']}." if state.get("stopped") else state["answer"]}

    # --- for the application ---
    def start(self, thread: str, task: str) -> Outcome:
        if self.graph.get_state(self._config(thread)).values:
            raise ValueError("this thread has already been used")
        return self._go(thread, {"task": task})

    def resume(self, thread: str, decision: Mapping[str, str]) -> Outcome:
        """decision: {"approval": token} or {"declined": why}. Anything else counts as no."""
        self._own(thread)
        if self.outcome(thread).status != "waiting":
            raise ValueError("this thread is not waiting for a person")
        # Wrapped, because LangGraph ignores an empty answer and gives some dict keys a meaning.
        return self._go(thread, Command(resume={"answer": decision}))

    def recover(self, thread: str) -> Outcome:
        """Continue after a crash, from the last saved step."""
        self._own(thread)
        saved = self.graph.get_state(self._config(thread))
        if "execute" in saved.next and saved.values["approval"] is None:
            call = saved.values["call"]
            now = self._open_run(saved.values["run"]).check(call["name"], call["arguments"])
            if now.risk_class >= RiskClass.WRITE_SOFT:  # nobody can tell whether it ran, so it is not run again
                self.graph.update_state(self._config(thread), as_node="refuse", values={
                    "attempt": asdict(refusal(call["name"], call["arguments"], f"interrupted. {MAY_HAVE_RUN}"))})
        return self._go(thread, None)

    def outcome(self, thread: str) -> Outcome:
        saved = self.graph.get_state(self._config(thread))
        state = saved.values
        status = "waiting" if saved.interrupts else "stopped" if state.get("stopped") else "done"
        if saved.next and not saved.interrupts:
            status = "interrupted"  # a crash: use recover()
        return Outcome(status, state.get("answer", ""), saved.interrupts[0].value if saved.interrupts else None,
                       state.get("attempts", []), Usage(**state.get("usage", {})))

    def _own(self, thread: str) -> None:
        run = self.graph.get_state(self._config(thread)).values.get("run")
        if run is not None:
            self._open_run(run)  # raises if the run belongs to someone else

    def _config(self, thread: str) -> dict:
        # Each step visits at most six nodes. The limit on steps ends the run long before this does.
        return {"configurable": {"thread_id": thread}, "recursion_limit": 6 * int(self._limits.steps) + 10}

    def _go(self, thread: str, value: Any) -> Outcome:
        # "sync" saves each step before the next one starts, so a crash cannot lose a finished step.
        self.graph.invoke(value, self._config(thread), durability="sync")
        return self.outcome(thread)
