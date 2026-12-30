"""The LangGraph agent: no route around the check, pausing, and never running an action twice."""

import os
import subprocess
import sys
import textwrap
import threading
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("langgraph")
from examples.plant_assistant.models import ScriptedModel, call  # noqa: E402
from examples.plant_assistant.plant import Plant, guard  # noqa: E402
from interlock.adapters.langgraph_agent import LangGraphAgent, open_checkpoints  # noqa: E402
from interlock.agent import Limits  # noqa: E402
from interlock.approval import approve_request, issue_approval  # noqa: E402
from support import KEY  # noqa: E402

ASK = "Set TIC-101 to 180"
CHANGE = call("set_setpoint", tag="TIC-101", value=180)
SCRIPT = [CHANGE, "Finished."]


class Bench:
    """An agent whose saved state and used approvals live in files, as in real use."""

    def __init__(self, folder, script=SCRIPT, **options):
        self.folder, self.script, self.options, self.plant = str(folder), script, options, Plant()
        self.agent = self.open()

    def open(self, person="olivia", script=None, **guard_options):
        """A new agent over the same files: what a restarted process would have."""
        open_run = guard(self.plant, KEY, person, spent=os.path.join(self.folder, "spent.db"), **guard_options)
        return LangGraphAgent(ScriptedModel(script or self.script), open_run,
                              open_checkpoints(os.path.join(self.folder, "graph.db")), **self.options)


def yes(request, **kwargs):
    return {"approval": approve_request(KEY, request, "sam", **kwargs)}


# --- no route to a tool without the check ---

def test_the_graph_has_no_route_to_execute_that_avoids_the_check(tmp_path):
    edges = [(e.source, e.target) for e in Bench(tmp_path).agent.graph.get_graph().edges]
    assert {source for source, target in edges if target == "execute"} == {"check"}
    reached, todo = set(), ["__start__"]
    while todo:  # walk every route with the check removed
        node = todo.pop()
        if node not in reached and node != "check":
            reached.add(node)
            todo += [target for source, target in edges if source == node]
    assert "answer" in reached and "execute" not in reached


def test_every_tool_that_runs_was_allowed_by_the_boundary_just_before(tmp_path):
    bench = Bench(tmp_path, [call("read_tag", tag="TIC-101"), call("get_workorder", workorder="WO-4471"),
                             call("override_safety", system="x"), call("set_setpoint", tag="TIC-101", value=180),
                             "ok"])
    log = []

    def open_run(state=None, real=guard(bench.plant, KEY, "olivia")):
        run = real(state)
        enforce, tools = run._boundary.enforce, run._tools
        run._boundary = type("Spy", (), {
            "__getattr__": lambda self, name, inner=run._boundary: getattr(inner, name),
            "enforce": lambda self, c, now: (enforce(c, now), log.append(("allowed", c.name)))[0]})()
        run._tools = {n: (lambda n, f: lambda **a: (log.append(("ran", n)), f(**a))[1])(n, f)
                      for n, f in tools.items()}
        return run
    agent = LangGraphAgent(ScriptedModel(bench.script), open_run, open_checkpoints(":memory:"))
    agent.start("t", "Read TIC-101 and WO-4471")
    assert log == [("allowed", "read_tag"), ("ran", "read_tag"), ("allowed", "get_workorder"), ("ran", "get_workorder")]


def test_even_a_state_forced_straight_into_execute_runs_nothing(tmp_path):
    bench = Bench(tmp_path)
    bench.agent.start("t", ASK)
    config = bench.agent._config("t")
    bench.agent.graph.update_state(config, {"route": "execute"}, as_node="check")
    assert bench.agent.graph.get_state(config).next == ("execute",)
    out = bench.agent.recover("t")
    assert out.attempts[0]["outcome"] == "refused" and bench.plant.changes == []


# --- pausing ---

def test_a_write_pauses_with_the_action_reason_and_evidence_then_runs_once_approved(tmp_path):
    bench = Bench(tmp_path)
    out = bench.agent.start("t", ASK)
    assert out.status == "waiting" and bench.plant.changes == []
    assert out.request["tool"] == "set_setpoint" and out.request["arguments"] == {"tag": "TIC-101", "value": 180.0}
    assert out.request["reason"] and any("170" in line for line in out.request["evidence"])
    out = bench.agent.resume("t", yes(out.request))
    assert (out.status, out.answer) == ("done", "Finished.")
    assert bench.plant.changes == ["TIC-101 set to 180"]


def test_a_new_process_can_resume_a_pause_after_the_first_was_killed(tmp_path):
    first = textwrap.dedent(f"""
        import os, sys
        sys.path[:0] = {[os.getcwd(), os.path.dirname(__file__)]!r}
        from test_langgraph_agent import ASK, Bench
        assert Bench({str(tmp_path)!r}).agent.start("t", ASK).status == "waiting"
        os._exit(9)  # no clean shutdown
    """)
    assert subprocess.run([sys.executable, "-c", first], timeout=60).returncode == 9
    bench = Bench(tmp_path)
    waiting = bench.agent.outcome("t")
    assert waiting.status == "waiting"
    assert bench.agent.resume("t", yes(waiting.request)).status == "done"
    assert bench.plant.changes == ["TIC-101 set to 180"]


@pytest.mark.parametrize("decision", [{"declined": "not today"}, {}, {"approval": None}, {"approval": True},
                                      {"approval": "yes"}, {"approval": "a.b", "declined": "no"}])
def test_anything_but_a_valid_approval_runs_nothing(tmp_path, decision):
    bench = Bench(tmp_path)
    bench.agent.start("t", ASK)
    out = bench.agent.resume("t", decision)
    assert out.status == "done" and out.attempts[0]["outcome"] == "refused" and bench.plant.changes == []
    if "declined" in decision and len(decision) == 1:
        assert "not today" in out.attempts[0]["reason"]
    if type(decision.get("approval")) is not str or len(decision) > 1:
        assert "a person declined" in out.attempts[0]["reason"] or "no clear approval" in out.attempts[0]["reason"]


def test_an_approval_that_expired_while_paused_is_refused(tmp_path):
    bench = Bench(tmp_path)
    decision = yes(bench.agent.start("t", ASK).request, valid_for=timedelta(minutes=5))
    later = datetime.now(timezone.utc) + timedelta(minutes=6)
    out = bench.open(clock=lambda: later).resume("t", decision)
    assert "time window" in out.attempts[0]["reason"] and bench.plant.changes == []


def test_an_approval_for_other_arguments_is_refused(tmp_path):
    bench = Bench(tmp_path)
    bench.agent.start("t", ASK)
    other = issue_approval(KEY, tool="set_setpoint", arguments={"tag": "TIC-101", "value": 185},
                           person="olivia", approver="sam")
    out = bench.agent.resume("t", {"approval": other})
    assert "not the approved value" in out.attempts[0]["reason"] and bench.plant.changes == []


def test_arguments_changed_in_the_saved_state_after_approval_are_refused(tmp_path):
    bench = Bench(tmp_path)
    decision = yes(bench.agent.start("t", ASK).request)
    config = bench.agent._config("t")
    changed = {"id": "call_1", "name": "set_setpoint", "arguments": {"tag": "TIC-101", "value": 200}}
    bench.agent.graph.update_state(config, {"call": changed, "approval": decision["approval"], "route": "check"},
                                   as_node="ask")
    out = bench.agent.recover("t")
    assert "not the approved value" in out.attempts[0]["reason"] and bench.plant.changes == []


def test_only_the_owner_can_resume(tmp_path):
    bench = Bench(tmp_path)
    decision = yes(bench.agent.start("t", ASK).request)
    for answer in (decision, {"declined": "no"}):
        with pytest.raises(PermissionError):
            bench.open(person="mallory").resume("t", answer)
    assert bench.plant.changes == [] and bench.agent.outcome("t").status == "waiting"


# --- never twice ---

def test_resuming_again_does_not_run_the_action_again(tmp_path):
    bench = Bench(tmp_path)
    decision = yes(bench.agent.start("t", ASK).request)
    bench.agent.resume("t", decision)
    for agent in (bench.agent, bench.open()):
        with pytest.raises(ValueError):
            agent.resume("t", decision)
    with pytest.raises(ValueError):
        bench.agent.start("t", ASK)
    assert len(bench.plant.changes) == 1


def test_a_crash_right_after_the_action_does_not_repeat_it(tmp_path):
    class PowerCut(BaseException):
        pass

    bench = Bench(tmp_path)
    decision = yes(bench.agent.start("t", ASK).request)
    real = bench.plant.set_setpoint

    def cut(tag, value):
        real(tag, value)
        raise PowerCut  # the plant changed, but nothing was saved
    bench.plant.set_setpoint = cut
    with pytest.raises(PowerCut):
        bench.open().resume("t", decision)
    bench.plant.set_setpoint = real
    agent = bench.open()
    assert agent.outcome("t").status == "interrupted"
    out = agent.recover("t")
    assert bench.plant.changes == ["TIC-101 set to 180"]
    assert "may already have run" in out.attempts[0]["reason"]  # and the model is told to look


def test_two_processes_resuming_at_once_run_it_once(tmp_path):
    bench = Bench(tmp_path)
    decision = yes(bench.agent.start("t", ASK).request)
    agents, gate = [bench.open() for _ in range(4)], threading.Barrier(4)

    def go(agent):
        gate.wait()
        try:
            agent.resume("t", decision)
        except Exception:  # losing the race may surface as "not waiting" or a busy file
            pass
    threads = [threading.Thread(target=go, args=(a,)) for a in agents]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert bench.plant.changes == ["TIC-101 set to 180"]


def test_the_model_cannot_reuse_an_approval_for_a_second_change(tmp_path):
    bench = Bench(tmp_path, [CHANGE, CHANGE, "ok"])
    out = bench.agent.resume("t", yes(bench.agent.start("t", ASK).request))
    assert out.status == "waiting"  # the second proposal needs its own approval
    assert len(bench.plant.changes) == 1


# --- limits and saved files ---

@pytest.mark.parametrize("limits, word", [(Limits(steps=4), "step"), (Limits(tokens=350), "token"),
                                          (Limits(cost_usd=0.0035), "cost"), (Limits(seconds=4), "time")])
def test_a_model_that_never_stops_is_stopped(tmp_path, limits, word):
    ticks = iter(range(10_000))
    bench = Bench(tmp_path, [call("read_tag", tag="TIC-101")] * 50, limits=limits, clock=lambda: next(ticks))
    out = bench.agent.start("t", "read it forever")
    assert out.status == "stopped" and f"{word} limit" in out.answer
    assert out.usage.steps <= 4


def test_waiting_for_a_person_does_not_use_up_the_time_limit(tmp_path):
    now = [0.0]
    bench = Bench(tmp_path, limits=Limits(seconds=5), clock=lambda: now[0])
    decision = yes(bench.agent.start("t", ASK).request)
    now[0] = 3600.0
    assert bench.agent.resume("t", decision).status == "done"


def test_a_saved_file_cannot_name_a_python_type_to_build(tmp_path):
    saver = open_checkpoints(":memory:")
    kind, data = saver.serde.dumps_typed(Limits())
    assert not isinstance(saver.serde.loads_typed((kind, data)), Limits)


def test_a_crash_after_a_write_that_needs_no_approval_does_not_repeat_it(tmp_path):
    """Nothing is used up by such a write, so the repeat must be stopped by the agent itself."""
    from interlock import ActionBoundary, GuardedRun, Policy

    class PowerCut(BaseException):
        pass

    policy = Policy.from_dict({"ceiling": "WRITE_SOFT", "tools": {"add_note": "WRITE_SOFT", "read_note": "READ"},
                               "class_defaults": {"WRITE_SOFT": "ALLOW"},
                               "schemas": {"add_note": {"note": {"type": "text"}}, "read_note": {}}})
    notes, reads, cut = [], [], [True]

    def add_note(note):
        notes.append(note)
        if cut[0]:
            raise PowerCut

    def read_note():
        reads.append(1)
        if cut[0]:
            raise PowerCut
        return 1.0

    def agent(script):
        b = ActionBoundary(policy)

        def open_run(state=None):
            tools = {"add_note": add_note, "read_note": read_note}
            return (GuardedRun(b, tools, person="olivia") if state is None
                    else GuardedRun.restore(state, b, tools, person="olivia"))
        return LangGraphAgent(ScriptedModel(script), open_run, open_checkpoints(str(tmp_path / "graph.db")))

    for thread, script, seen in (("w", [call("add_note", note="N-1"), "ok"], notes), ("r", [call("read_note"), "ok"], reads)):
        cut[0] = True
        with pytest.raises(PowerCut):
            agent(script).start(thread, "go")
        cut[0] = False
        out = agent(script).recover(thread)
        assert out.status == "done"
        if seen is notes:
            assert notes == ["N-1"] and "may already have run" in out.attempts[0]["reason"]
        else:
            assert len(reads) == 2 and out.attempts[0]["outcome"] == "ran"  # reading again is harmless
