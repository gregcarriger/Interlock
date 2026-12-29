import json

import pytest

from interlock import Policy, strictjson
from interlock.cli import main
from support import KEY


@pytest.mark.parametrize("change", [
    {"deny_tool": ["set_setpoint"]},                       # misspelled setting
    {"deny_tools": ["set_setpiont"]},                      # misspelled tool
    {"deny_tools": "set_setpoint"},                        # string instead of list
    {"require_authorization": "false"},                    # string instead of boolean
    {"unknown_tool_class": "READ"},
    {"tools": {"send": "ADVISORY"}, "outbound_tools": ["send"]},
    {"tools": {"send": "WRITE_SOFT"}, "outbound_tools": ["send"], "allow_tools": ["send"]},
    {"tools": {"t": "READ"}, "schemas": {"t": {"tag": {"type": "tga"}}}},
    {"tools": {"t": "READ"}, "schemas": {"t": {"tag": {"type": "tag", "requird": True}}}},
    {"tools": {"t": "WRITE_SOFT"}, "schemas": {"t": {"value": {"type": "tag_value"}}}},
])
def test_policy_mistakes_are_errors(change):
    with pytest.raises(ValueError):
        Policy.from_dict(change)


@pytest.mark.parametrize("text", ['{"value": 180, "value": 2500}', '{"value": NaN}', '{"value": Infinity}'])
def test_ambiguous_json_is_an_error(text, capsys):
    with pytest.raises(ValueError):
        strictjson.loads(text)
    assert main(["guard", "--tool", "set_setpoint", "--args", text]) == 2


def test_partial_class_defaults_keep_the_safe_defaults():
    policy = Policy.from_dict({"class_defaults": {"READ": "ALLOW"}})
    assert {k.name: v.value for k, v in policy.class_defaults.items()} == {
        "READ": "ALLOW", "ADVISORY": "ALLOW", "WRITE_SOFT": "CONFIRM", "WRITE_OPERATIONAL": "DENY"}


def test_approve_then_guard(monkeypatch, capsys):
    monkeypatch.setenv("INTERLOCK_APPROVAL_KEY", KEY.decode())
    assert main(["approve", "--tool", "set_setpoint", "--args", '{"tag": "TIC-101"}', "--range", "value=150:200",
                 "--person", "olivia", "--approver", "sam"]) == 0
    token = capsys.readouterr().out.strip()

    def guard(value, *extra):
        return main(["guard", "--tool", "set_setpoint", "--args", json.dumps({"tag": "TIC-101", "value": value}),
                     "--provenance", "operator", "--person", "olivia", "--approval", token, *extra])

    assert guard(180, "--current", "170") == 0
    assert guard(210, "--current", "170") == 1
    assert guard(180) == 1  # step limit cannot be checked
    monkeypatch.delenv("INTERLOCK_APPROVAL_KEY")
    assert guard(180, "--current", "170") == 2


def test_missing_detector_is_an_error_not_a_pass():
    assert main(["check", "--detector", "no-such/model", "hello"]) == 2


def test_scan_command_lists_tools_it_could_not_judge(capsys):
    assert main(["scan", "--input", "tests/fixtures/sample_log.jsonl"]) == 1
    assert "list_spare_parts" in capsys.readouterr().out
