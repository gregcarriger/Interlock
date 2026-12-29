"""The audit log must show tampering, and stopping somebody must work at once."""

import json
import os
from pathlib import Path

import pytest

from interlock.audit import AuditError, AuditLog, redact
from interlock.registry import Registry
from interlock.schema import ToolSchema

KEY = b"an-audit-key-only-for-the-tests!"


# --- audit log ---
@pytest.fixture
def log(tmp_path):
    log = AuditLog(str(tmp_path / "audit.jsonl"), KEY)
    for n in range(4):
        log.append(person="olivia", tool="set_setpoint", decision="DENY", value=n)
    return log


def lines(log):
    return log._path.read_text().splitlines()


def write(log, kept):
    log._path.write_text("".join(line + "\n" for line in kept))


def test_a_clean_log_verifies_and_can_be_continued(log):
    assert log.verify() == 4
    again = AuditLog(str(log._path), KEY)
    again.append(tool="read_tag")
    assert again.verify() == 5


@pytest.mark.parametrize("change", [
    lambda kept: [kept[0].replace("DENY", "ALLOW"), *kept[1:]],
    lambda kept: [kept[0].replace("olivia", "someone"), *kept[1:]],
    lambda kept: [kept[0], *kept[2:]],
    lambda kept: [kept[1], kept[0], *kept[2:]],
    lambda kept: [*kept, kept[3]],
    lambda kept: kept[:-1],  # the end cut off: a plain hash chain does not notice this
    lambda kept: kept[:1],
    lambda kept: [],
    lambda kept: [*kept, "{}"],
    lambda kept: [*kept, "not json"],
    lambda kept: [*kept, "[]"],
])
def test_any_change_is_noticed_and_the_log_is_not_continued(log, change):
    write(log, change(lines(log)))
    with pytest.raises(AuditError):
        log.verify()
    with pytest.raises(AuditError):
        AuditLog(str(log._path), KEY)


def test_a_shorter_log_with_a_made_up_head_is_noticed(log):
    kept = lines(log)[:2]
    write(log, kept)
    log._head_path.write_text(f"2 {json.loads(kept[1])['hash']} {'0' * 64}\n")
    with pytest.raises(AuditError):
        log.verify()


def test_a_missing_head_is_noticed(log):
    log._head_path.unlink()
    with pytest.raises(AuditError):
        log.verify()


def test_another_key_cannot_make_or_check_entries(log):
    with pytest.raises(AuditError):
        AuditLog(str(log._path), b"x" * 32)


def test_a_head_kept_elsewhere_shows_that_an_older_copy_was_put_back(log):
    old_log, old_head = log._path.read_text(), log._head_path.read_text()
    log.append(tool="set_setpoint")
    kept_elsewhere = log.head()
    assert log.verify(kept_elsewhere) == 5
    log._path.write_text(old_log), log._head_path.write_text(old_head)
    assert log.verify() == 4  # the known limit: on its own, the log cannot tell
    with pytest.raises(AuditError):
        log.verify(kept_elsewhere)


def test_a_crash_between_an_entry_and_its_head_is_not_damage(log):
    head = log._head_path.read_text()
    log.append(tool="read_tag")
    log._head_path.write_text(head)
    again = AuditLog(str(log._path), KEY)
    again.append(tool="read_tag")
    assert AuditLog(str(log._path), KEY).verify() == 6


def test_a_full_disk_is_an_error_and_leaves_no_half_entry(log, monkeypatch):
    def full(handle):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", full)
        with pytest.raises(AuditError):
            log.append(tool="set_setpoint")
    assert log.verify() == 4
    log.append(tool="read_tag")
    assert log.verify() == 5


def test_free_text_and_unknown_arguments_are_not_logged():
    schema = ToolSchema.from_dict({"to": {"type": "text"}, "tag": {"type": "tag"}, "value": {"type": "tag_value"}})
    shown = redact(schema, {"to": "private@site.example", "tag": "TIC-101", "value": 180, "password": "hunter2"})
    assert shown == {"to": "[text, 20 characters]", "tag": "TIC-101", "value": 180.0}
    assert redact(schema, {"tag": "a secret in the wrong place"}) == {"tag": "[not valid, not shown]"}
    assert redact(None, {"a": 1}) == {} and redact(schema, "text") == {}


# --- registry ---
INVENTORY = {
    "users": {"olivia": {"tools": ["read_tag", "get_workorder"], "only": {"workorder": ["WO-1"]}},
              "omar": {"tools": ["read_tag"]},
              "sam": {"may_approve": True}},
    "agents": {"helper": {"owner": "sam", "users": ["olivia", "omar"], "tools": ["read_tag", "get_workorder"]},
               "other": {"owner": "sam", "users": ["olivia"], "tools": ["read_tag"]}},
}


@pytest.fixture
def registry(tmp_path):
    (tmp_path / "stopped").mkdir()
    (tmp_path / "registry.json").write_text(json.dumps(INVENTORY))
    return Registry(str(tmp_path / "registry.json"), str(tmp_path / "stopped"))


def rule(refusal):
    return refusal and refusal.rule


def test_both_the_user_and_the_agent_must_be_allowed(registry):
    assert registry.refusal("olivia", "helper", "read_tag") is None
    assert rule(registry.refusal("omar", "helper", "get_workorder")) == "permission"  # the agent may, the user may not
    assert rule(registry.refusal("olivia", "other", "get_workorder")) == "permission"  # the other way round
    assert rule(registry.refusal("omar", "other", "read_tag")) == "agent"
    assert rule(registry.refusal(None, "helper")) == "user" and rule(registry.refusal("eve", "helper")) == "user"
    assert rule(registry.refusal("olivia", None)) == "agent"


def test_a_user_reaches_only_their_own_records(registry):
    def ask(arguments):
        return rule(registry.refusal("olivia", "helper", "get_workorder", arguments, {"workorder"}))
    assert ask({"workorder": "WO-1"}) is None
    assert ask({"workorder": "WO-2"}) == "permission"
    assert ask({}) == "permission"  # leaving it out must not return everything
    assert ask({"workorder": ["WO-1"]}) == "permission"


def test_stopping_one_leaves_the_others_alone(registry):
    registry.stop("user", "olivia")
    assert rule(registry.refusal("olivia", "helper")) == "user" and registry.refusal("omar", "helper") is None
    registry.allow_again("user", "olivia")
    registry.stop("agent", "other")
    assert rule(registry.refusal("olivia", "other")) == "agent" and registry.refusal("olivia", "helper") is None
    assert [(a["agent"], a["state"]) for a in registry.inventory()] == [("helper", "active"), ("other", "stopped")]


def test_the_kill_switch_stops_everything(registry):
    registry.stop("kill")
    assert rule(registry.refusal("olivia", "helper", "read_tag")) == "kill_switch"
    assert not registry.may_approve("sam")
    registry.allow_again("kill")
    assert registry.refusal("olivia", "helper", "read_tag") is None and registry.may_approve("sam")


def test_a_typing_mistake_is_not_a_successful_stop(registry):
    for kind, name in (("user", "olivai"), ("agent", "olivia"), ("tool", "x"), ("user", "../kill"), ("kill", "x")):
        with pytest.raises(ValueError):
            registry.stop(kind, name)


@pytest.mark.parametrize("damage", [
    lambda folder: (folder / "registry.json").write_text("{"),
    lambda folder: (folder / "registry.json").write_text('{"users": {}, "users": {}}'),
    lambda folder: (folder / "registry.json").unlink(),
    lambda folder: (folder / "stopped").rmdir(),
])
def test_nothing_is_permitted_when_the_registry_cannot_be_read(registry, tmp_path, damage):
    damage(tmp_path)
    assert rule(registry.refusal("olivia", "helper", "read_tag")) == "registry" and not registry.may_approve("sam")


@pytest.mark.parametrize("change", [
    {"users": {"olivia": {"tols": []}}}, {"users": {"olivia": {"tools": "read_tag"}}}, {"users": {"..": {}}},
    {"users": {"olivia": {"may_approve": "yes"}}}, {"users": {"olivia": {"only": {"tag": "TIC-101"}}}},
    {"agents": {"helper": {"owner": "nobody"}}},
])
def test_a_mistake_in_the_file_stops_the_start(tmp_path, change):
    (tmp_path / "r.json").write_text(json.dumps(change))
    with pytest.raises(ValueError):
        Registry(str(tmp_path / "r.json"), str(tmp_path))


def test_the_example_registry_loads():
    example = Path(__file__).parents[1] / "examples" / "plant_mcp" / "registry.json"
    Registry(str(example), str(example.parent))


# --- command line ---
def test_the_command_line_stops_lists_and_checks(registry, log, tmp_path, monkeypatch, capsys):
    from interlock.cli import main
    monkeypatch.setenv("INTERLOCK_AUDIT_KEY", KEY.decode())
    where = ["--registry", str(tmp_path / "registry.json"), "--stopped", str(tmp_path / "stopped")]
    assert main(["stop", "agent", "helper", *where]) == 0 and rule(registry.refusal("olivia", "helper")) == "agent"
    assert main(["agents", *where]) == 0 and "helper  [stopped]  owner: sam" in capsys.readouterr().out
    assert main(["allow", "agent", "helper", *where]) == 0 and registry.refusal("olivia", "helper") is None
    assert main(["stop", "everything", *where]) == 0 and rule(registry.refusal("olivia", "helper")) == "kill_switch"
    assert main(["stop", "agent", "helpr", *where]) == 2  # not known, so nothing was stopped
    assert main(["audit", str(log._path)]) == 0 and "[OK] 4 entries" in capsys.readouterr().out
    write(log, lines(log)[:-1])
    assert main(["audit", str(log._path)]) == 1 and "[DAMAGED]" in capsys.readouterr().out
    assert main(["audit", str(tmp_path / "missing.jsonl")]) == 2 and not (tmp_path / "missing.jsonl.head").exists()
