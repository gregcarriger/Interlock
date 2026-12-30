"""One test per hole found in the 2026-12 self-audit. Letters match docs/AUDIT.md. The letters p, t, u and x were
about the text scan, which has been removed.

Every call here comes from an authenticated operator holding a valid approval,
because that is the situation in which the original code said ALLOW.
"""

import os
import re

import pytest

from interlock import BoundaryDenied, Policy, ToolCall
from interlock.cli import main
from interlock.envelope import EnvelopeRegistry
from support import SAFE, boundary, decide

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_control_the_approved_change_is_allowed():
    assert decide("set_setpoint", dict(SAFE)) == "ALLOW"


@pytest.mark.parametrize("tool", ["override_safety", "command_equipment", "delete_everything"])
def test_a_approval_does_not_unlock_another_tool(tool):
    assert decide(tool, {"tag": "TIC-101"}) == "DENY"


def test_b_unsafe_value_beside_a_safe_one():
    assert decide("set_setpoint", {"tag": "TIC-101", "value": 180, "setpoint": 2500}) == "DENY"


@pytest.mark.parametrize("args", [
    {"tag": "TIC-101", "value": float("nan")},
    {"tag": "TIC-101", "value": "2500 degC"},
    {"tag": "TIC-101", "value": "1_80"},
    {"tag": "TIC-101", "value": "１８０"},
    {"tag": "TIC-101", "value": True},
    {"tag": "TIC-101", "value": 10 ** 400},
    {"tag": "TIC-101", "target_value": 2500},
    {"tag": "TIC-101", "params": {"value": 2500}},
    {"tag": "TIC-101"},
    {"value": 180},
])
def test_c_unreadable_arguments(args):
    assert decide("set_setpoint", args) == "DENY"


@pytest.mark.parametrize("tag", ["pic-305", " PIC-305", "PIC-305 ", "РIC-305", "PIC\u2011305"])
def test_d_tag_spelling_does_not_dodge_the_safety_critical_rule(tag):
    assert decide("set_setpoint", {"tag": tag, "value": 5}, matching=True) == "DENY"


def test_e_step_limit_is_applied():
    assert decide("set_setpoint", {"tag": "TIC-101", "value": 280}, matching=True, current=100.0) == "DENY"


def test_f_enforce_stops_an_action_that_needs_confirmation():
    call = ToolCall("draft_workorder", {"summary": "vibration on P-12"})
    assert boundary().evaluate(call).action.value == "CONFIRM"
    with pytest.raises(BoundaryDenied):
        boundary().enforce(call)


def test_i_every_document_referred_to_exists():
    missing = set()
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("build", "dist")]
        for name in files:
            if name.endswith((".md", ".py", ".json")) and name != "AUDIT.md" and folder != os.path.join(ROOT, "tests"):
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    for doc in re.findall(r"\b[A-Z][A-Z_]+\.md\b", fh.read()):
                        if not any(os.path.exists(os.path.join(ROOT, d, doc)) for d in ("", "docs")):
                            missing.add(doc)
    assert not missing


def test_m_safety_critical_rule_applies_without_a_value():
    assert decide("command_equipment", {"tag": "PIC-305", "command": "open"}, matching=True) == "DENY"


def test_n_tag_without_limits_is_denied():
    assert decide("set_setpoint", {"tag": "ZZZ-9", "value": 180}, matching=True) == "DENY"


def test_q_allowlist_does_not_skip_confirmation():
    policy = Policy.default()
    policy.allow_tools.add("set_setpoint")
    call = ToolCall("set_setpoint", {"tag": "TIC-101", "value": 299})
    assert boundary(policy, current=290.0).evaluate(call).action.value == "CONFIRM"


def test_r_denylist_cannot_be_dodged_by_case():
    policy = Policy.default()
    policy.deny_tools.add("set_setpoint")
    assert decide("Set_Setpoint", dict(SAFE), policy=policy) == "DENY"


@pytest.mark.parametrize("spec", [
    {"min": 50, "maximum": 300}, {"min": 50}, {"min": 300, "max": 50},
    {"min": 50, "max": float("nan")}, {"min": 50, "max": 300, "safety_critical": "false"},
])
def test_s_bad_limits_file_is_rejected(spec):
    with pytest.raises(ValueError):
        EnvelopeRegistry.from_dict({"tags": {"TIC-101": spec}})


def test_v_checked_arguments_cannot_change_afterwards():
    args = {"tag": "TIC-101"}
    result = boundary().enforce(ToolCall("read_tag", args))
    args["tag"] = "PIC-305"
    assert result.arguments["tag"] == "TIC-101"
    with pytest.raises(TypeError):
        result.arguments["tag"] = "PIC-305"


def test_w_guard_exit_code_for_confirm_is_not_success():
    assert main(["guard", "--tool", "draft_workorder", "--args", '{"summary": "x"}']) not in (0, 1)
