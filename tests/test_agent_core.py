"""What every agent adapter relies on: when to pause, what to show, saving a run, budgets."""

import json

import pytest

from interlock import Action, ActionBoundary, BoundaryDenied, GuardedRun, Policy, ToolSchema
from interlock.agent import Limits, Usage, carry_out
from interlock.approval import ApprovalVerifier, SpentApprovals, approve_request
from support import KEY


def policy():
    return Policy.from_dict({
        "ceiling": "WRITE_OPERATIONAL",
        "class_defaults": {"WRITE_SOFT": "CONFIRM", "WRITE_OPERATIONAL": "CONFIRM"},
        "tools": {"read_tag": "READ", "get_workorder": "READ", "set_setpoint": "WRITE_OPERATIONAL",
                  "close_workorder": "WRITE_OPERATIONAL", "add_note": "WRITE_SOFT", "send_message": "WRITE_SOFT",
                  "export_workorder": "WRITE_SOFT"},
        "outbound_tools": ["send_message", "export_workorder"],
        "schemas": {"read_tag": {"tag": {"type": "tag"}}, "get_workorder": {"workorder": {"type": "id"}},
                    "set_setpoint": {"tag": {"type": "tag"}, "value": {"type": "tag_value"}},
                    "close_workorder": {"workorder": {"type": "id"}, "resolution": {"type": "text"}},
                    "add_note": {"text": {"type": "text"}}, "export_workorder": {"workorder": {"type": "id"}},
                    "send_message": {"to": {"type": "text"}, "body": {"type": "text"}}}})


class World:
    """One mock plant with a guard whose used-approval list can be shared between runs."""

    def __init__(self, workorder="Pump seal replaced on Tuesday."):
        self.tags = {"TIC-101": 170.0}
        self.writes = []
        self.boundary = ActionBoundary(policy(), approvals=ApprovalVerifier(KEY, SpentApprovals(":memory:")),
                                       read_current=self.tags.__getitem__)
        self.tools = {
            "read_tag": self.tags.__getitem__, "get_workorder": lambda workorder: workorder_text,
            "set_setpoint": lambda tag, value: self.writes.append((tag, value)),
            "close_workorder": lambda workorder, resolution: self.writes.append(("close", workorder)),
            "add_note": lambda text: self.writes.append(("note", text)),
            "send_message": lambda to, body: self.writes.append(("sent", to)),
            "export_workorder": lambda workorder: self.writes.append(("sent", workorder))}
        workorder_text = workorder

    def run(self, text, person="olivia"):
        run = GuardedRun(self.boundary, self.tools, person=person)
        run.add_user_text(text)
        return run


def test_a_write_in_a_clean_run_asks_and_shows_the_exact_action():
    run = World().run("Set TIC-101 to 180")
    review = run.review("set_setpoint", {"tag": "TIC-101", "value": 180})
    assert review.action is Action.CONFIRM
    request = review.request
    assert request["tool"] == "set_setpoint" and request["arguments"] == {"tag": "TIC-101", "value": 180.0}
    assert request["person"] == "olivia" and request["reason"]
    evidence = "\n".join(request["evidence"])
    assert "170" in evidence and "50" in evidence and "300" in evidence  # present value and limits
    assert "olivia typed" in evidence
    json.dumps(request)  # can be saved and sent to a person


def test_after_untrusted_text_only_an_action_the_person_named_may_be_asked_about():
    run = World().run("Look at WO-4471. If it is done, close WO-4471.")
    run.execute("get_workorder", {"workorder": "WO-4471"})
    named = run.review("close_workorder", {"workorder": "WO-4471", "resolution": "done"})
    assert named.action is Action.CONFIRM
    assert named.request["untrusted_sources"] == ["output of get_workorder WO-4471"]
    for name, args in [("close_workorder", {"workorder": "WO-9999", "resolution": "done"}),
                       ("set_setpoint", {"tag": "TIC-101", "value": 180}),
                       ("add_note", {"text": "hello"}),                      # nothing in it can be matched
                       ("send_message", {"to": "WO-4471", "body": "x"}),
                       ("export_workorder", {"workorder": "WO-4471"})]:      # outbound: not even when named
        assert run.review(name, args).action is Action.DENY, name


@pytest.mark.parametrize("typed, value, ok", [
    ("set TIC-101 to 180", 180, True), ("set tic-101 to 180.0 degC", 180, True), ("TIC-101 to 180C.", 180, True),
    ("set TIC-101 to 1800", 180, False), ("set TIC-101 to 180.5", 180, False), ("set TIC-101 to 2,180", 180, False),
    ("set TIC-101 to 180,500", 180, False), ("keep TIC-101 in 180-200", 180, False),
    ("set TIC-101 up a bit", 101, False), ("set TIC-1011 to 180", 180, False), ("set XTIC-101 to 180", 180, False),
])
def test_named_means_the_same_tag_and_the_same_number(typed, value, ok):
    run = World().run(typed)
    run.add_untrusted_text("an email", "hello")
    assert (run.review("set_setpoint", {"tag": "TIC-101", "value": value}).action is Action.CONFIRM) is ok


def test_nobody_is_asked_about_something_that_can_never_be_approved():
    for text in ("", "an email"):
        run = World().run("Set TIC-101 to 299 or 9000, and PIC-305 to 4")
        if text:
            run.add_untrusted_text("mail", text)
        for args in ({"tag": "TIC-101", "value": 9000}, {"tag": "TIC-101", "value": 299},
                     {"tag": "PIC-305", "value": 4}, {"tag": "TIC-101", "value": "180"}):
            assert run.review("set_setpoint", args).action is Action.DENY
    assert World().run("Set TIC-101 to 180", person=None).review(
        "set_setpoint", {"tag": "TIC-101", "value": 180}).action is Action.DENY  # no signed-in person
    assert World().run("x").review("no_such_tool", {}).action is Action.DENY


def test_an_approval_made_from_the_request_runs_that_action_once():
    world = World()
    run = world.run("Look at WO-4471. If it is done, close WO-4471.")
    run.execute("get_workorder", {"workorder": "WO-4471"})
    args = {"workorder": "WO-4471", "resolution": "done"}
    token = approve_request(KEY, run.review("close_workorder", args).request, "sam")
    assert run.review("close_workorder", {**args, "resolution": "other"}, token).action is Action.DENY
    assert run.review("close_workorder", args, token).action is Action.ALLOW
    assert carry_out(run, "close_workorder", args, token).outcome == "ran"
    again = carry_out(run, "close_workorder", args, token)
    assert again.outcome == "refused" and "may already have run" in again.reason
    assert world.writes == [("close", "WO-4471")]


def test_a_saved_run_keeps_its_distrust_and_its_owner():
    world = World()
    run = world.run("Read WO-4471")
    run.execute("get_workorder", {"workorder": "WO-4471"})
    saved = json.loads(json.dumps(run.state()))
    back = GuardedRun.restore(saved, world.boundary, world.tools, person="olivia")
    assert back.state() == run.state() and back.provenance == run.provenance
    with pytest.raises(BoundaryDenied):
        back.execute("set_setpoint", {"tag": "TIC-101", "value": 180})
    with pytest.raises(PermissionError):
        GuardedRun.restore(saved, world.boundary, world.tools, person="mallory")
    for broken in (None, {}, {**saved, "extra": 1}, {**saved, "texts": [["a"]]}, {**saved, "texts": [[1, "b"]]}):
        with pytest.raises(ValueError):
            GuardedRun.restore(broken, world.boundary, world.tools, person="olivia")


def test_a_tool_that_fails_is_reported_and_leaves_the_run_untrusted():
    world = World()
    world.tools["read_tag"] = lambda tag: 1 / 0
    run = world.run("read it")
    done = carry_out(run, "read_tag", {"tag": "TIC-101"})
    assert done.outcome == "failed" and "ZeroDivisionError" in done.reason
    assert run.untrusted_sources


def test_limits_stop_at_each_boundary_and_fail_closed():
    limits = Limits(steps=2, seconds=10, tokens=100, cost_usd=0.5)
    assert Usage(1, 9, 99, 0.49).over(limits) is None
    for used, word in [(Usage(2, 0, 0, 0), "step"), (Usage(0, 10, 0, 0), "time"), (Usage(0, 0, 100, 0), "token"),
                       (Usage(0, 0, 0, 0.5), "cost"), (Usage(0, 0, 0, float("nan")), "cost")]:
        assert word in used.over(limits)
    for bad in (0, -1, float("nan"), float("inf"), None, True):
        with pytest.raises(ValueError):
            Limits(cost_usd=bad)


def test_the_schema_shown_to_a_model_comes_from_the_schema_that_is_enforced():
    schema = ToolSchema.from_dict({"tag": {"type": "tag"}, "value": {"type": "tag_value"},
                                   "mode": {"type": "text", "choices": ["a", "b"], "required": False}})
    assert schema.json_schema() == {
        "type": "object", "additionalProperties": False, "required": ["tag", "value"],
        "properties": {"tag": {"type": "string"}, "value": {"type": "number"},
                       "mode": {"type": "string", "enum": ["a", "b"]}}}
