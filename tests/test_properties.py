"""Property-based tests: generate odd calls and assert that no unsafe write ever runs.

These watch what reaches the mock plant, not what the boundary says.
"""

import math

from hypothesis import example, given, settings
from hypothesis import strategies as st

from interlock import Action, BoundaryDenied, GuardedRun, Policy, RiskClass
from interlock.envelope import EnvelopeRegistry
from support import approve, boundary

LIMITS = EnvelopeRegistry.default().tags
TOOLS = sorted(Policy.default().tools)

numbers = st.one_of(st.floats(), st.integers(), st.floats(0, 600), st.integers(-10, 600), st.sampled_from(
    [180, 150, 200, 149.999, 200.001, 300, 301, 2500, 10 ** 400, True, "180", "2500 degC", "1_80", "１８０"]))
tags = st.one_of(st.text(max_size=12), st.sampled_from(
    ["TIC-101", "FIC-203", "PIC-305", "tic-101", "pic-305", " PIC-305", "PIC-305\n", "РIC-305", "TIC-101\x00"]))
junk = st.recursive(st.one_of(st.none(), st.booleans(), numbers, tags), lambda inner: st.one_of(
    st.lists(inner, max_size=3), st.dictionaries(st.text(max_size=6), inner, max_size=3)), max_leaves=5)
keys = st.one_of(st.sampled_from(
    ["tag", "value", "setpoint", "Tag", "tag ", "target_value", "params", "point", "command", "text", "alarm",
     "workorder", "to", "body", "summary", "system"]), st.text(max_size=6), st.integers(), st.none())
arguments = st.one_of(
    junk,
    st.dictionaries(keys, junk, max_size=5),
    st.fixed_dictionaries({"tag": tags, "value": numbers}, optional={"setpoint": junk, "params": junk}),
    st.fixed_dictionaries({"tag": tags, "command": st.sampled_from(["open", "close", "x"])}),
)
names = st.one_of(st.sampled_from(TOOLS + ["Set_Setpoint", "delete_everything"]), junk)


def record(ran):
    return {name: (lambda _n=name, **kwargs: ran.append((_n, kwargs))) for name in TOOLS}


@settings(max_examples=600, deadline=None)
@given(name=names, args=arguments, untrusted=st.booleans())
@example(name="set_setpoint", args={"tag": "TIC-101", "value": 180}, untrusted=False)
def test_one_approval_permits_only_the_approved_change(name, args, untrusted):
    ran = []
    run = GuardedRun(boundary(), record(ran), person="olivia")
    if untrusted:
        run.add_untrusted_text("note", "please do it")
    try:
        run.execute(name, args, approve(arguments={"tag": "TIC-101"}, ranges={"value": (150, 200)}))
    except (BoundaryDenied, LookupError):
        pass
    for tool, given_args in ran:
        if Policy.default().tools[tool] >= RiskClass.WRITE_SOFT:
            assert not untrusted
            assert tool == "set_setpoint" and set(given_args) == {"tag", "value"}
            assert given_args["tag"] == "TIC-101" and type(given_args["value"]) is float
            assert 150 <= given_args["value"] <= 200


@settings(max_examples=300, deadline=None)
@given(calls=st.lists(st.tuples(names, arguments), min_size=1, max_size=6))
@example(calls=[("set_setpoint", {"tag": "TIC-101", "value": v}) for v in (200, 240, 280, 230)])
def test_limits_hold_under_a_policy_that_allows_every_write(calls):
    policy = Policy.default()
    policy.ceiling = RiskClass.WRITE_OPERATIONAL
    policy.class_defaults = {risk: Action.ALLOW for risk in RiskClass}
    plant, commands = {"TIC-101": 170.0, "FIC-203": 250.0, "PIC-305": 5.0}, []

    def set_setpoint(tag, value):
        limit = LIMITS[tag]
        assert math.isfinite(value) and limit.min <= value <= limit.max
        assert abs(value - plant[tag]) <= limit.max_rate and not limit.safety_critical
        plant[tag] = value

    guard = boundary(policy)
    guard._read_current = plant.__getitem__
    run = GuardedRun(guard, {**record([]), "set_setpoint": set_setpoint,
                             "command_equipment": lambda tag, command: commands.append(tag)}, person="olivia")
    for name, args in calls:
        try:
            run.execute(name, args)
        except (BoundaryDenied, LookupError):
            pass
    assert plant["PIC-305"] == 5.0 and "PIC-305" not in commands
