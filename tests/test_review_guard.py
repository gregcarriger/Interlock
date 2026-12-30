"""Faults that an outside review found in the MCP guard and its parts. Each test failed before its fix."""

import json
import threading
import time
import tracemalloc

import pytest

from interlock.audit import AuditError, AuditLog
from interlock.registry import Registry

KEY = b"an-audit-key-only-for-the-tests!"
CHANGE = {"tag": "TIC-101", "value": 180}


@pytest.fixture
def s():
    pytest.importorskip("mcp")
    pytest.importorskip("jwt")
    from examples.plant_mcp.local import site
    with site() as running:
        yield running


def text(result):
    return result.content[0].text


def allow(s, change):
    assert s.approve(s.ask("set_setpoint", change)) == 200


def post(s, person, body):
    return s.http("POST", f"{s.approvals.url}/requests", s.person_token(person), body)


# --- the step limit ---
def test_two_approved_changes_at_once_cannot_beat_the_step_limit(s):
    changes = [{"tag": "TIC-101", "value": value} for value in (125, 215)]
    for change in changes:
        allow(s, change)
    tools, jumps = s.plant.tools(), []

    def slow(tag, value):
        jumps.append(abs(value - s.plant.tags[tag]))
        time.sleep(0.2)
        tools["set_setpoint"](tag, value)
    s.plant.tools = lambda: {**tools, "set_setpoint": slow}
    answers = []
    threads = [threading.Thread(target=lambda c=c: answers.append(s.call("set_setpoint", c))) for c in changes]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert jumps == [45.0] and sorted(a.is_error for a in answers) == [False, True]
    assert "max step" in next(text(a) for a in answers if a.is_error)


def test_a_changed_value_tool_is_not_trusted_for_the_step_limit(s):
    allow(s, CHANGE)
    s.descriptions["read_tag"] = "Reads a tag, now differently."
    answer = s.call("set_setpoint", CHANGE)
    assert answer.is_error and "current value is not available" in text(answer) and s.plant.changes == []


# --- the approval service ---
def test_only_a_known_active_person_can_take_a_waiting_place(s):
    body = {"tool": "set_setpoint", "arguments": CHANGE}
    assert post(s, "stranger", body)[0] == 403
    s.registry.stop("user", "olivia")
    assert post(s, "olivia", body)[0] == 403
    s.registry.allow_again("user", "olivia")
    s.registry.stop("kill")
    assert post(s, "olivia", body)[0] == 403


def test_one_person_cannot_fill_the_waiting_list(s, monkeypatch):
    from interlock.adapters import approvals
    monkeypatch.setattr(approvals, "MOST_PER_PERSON", 3)
    body = {"tool": "set_setpoint", "arguments": CHANGE}
    assert [post(s, "omar", body)[0] for _ in range(4)] == [201, 201, 201, 429]
    assert post(s, "olivia", body)[0] == 201


def test_a_request_that_nobody_answers_goes_away(s, monkeypatch):
    from interlock.adapters import approvals
    monkeypatch.setattr(approvals, "WAITS_FOR", 0.1)
    number = s.ask("set_setpoint", CHANGE)
    time.sleep(0.2)
    assert s.approve(number) == 404


def test_a_very_large_request_is_turned_away(s):
    assert post(s, "olivia", {"tool": "set_setpoint", "arguments": {"tag": "T" * 200_000, "value": 1}})[0] == 413


def test_stopping_an_approver_also_stops_what_they_have_approved(s):
    allow(s, CHANGE)
    s.registry.stop("user", "sam")
    answer = s.call("set_setpoint", CHANGE)
    assert answer.is_error and "needs an approval" in text(answer) and s.plant.changes == []


# --- the guard's own state ---
def test_a_deleted_audit_log_or_list_of_used_approvals_stops_the_start(tmp_path):
    pytest.importorskip("mcp")
    from interlock.adapters.serve import open_state
    log, spent = open_state(tmp_path, KEY)
    log.append(tool="read_tag")
    assert open_state(tmp_path, KEY)[0].verify() == 1
    saved = {p: p.read_bytes() for p in tmp_path.iterdir()}
    (tmp_path / "spent.db").unlink()
    with pytest.raises(AuditError):  # or an approval could be used again
        open_state(tmp_path, KEY)
    for path, content in saved.items():
        path.write_bytes(content)
    (tmp_path / "audit.jsonl").unlink(), (tmp_path / "audit.jsonl.head").unlink()
    with pytest.raises(AuditError):
        open_state(tmp_path, KEY)
    assert not (tmp_path / "audit.jsonl.head").exists()  # and trying does not start a new one


def test_checking_a_long_log_does_not_hold_it_all_in_memory(tmp_path):
    log = AuditLog(str(tmp_path / "a.jsonl"), KEY)
    log._store_head = lambda: None  # one write per entry is enough here
    for n in range(3000):
        log.append(tool="read_tag", reason="x" * 300)
    del log._store_head
    log._store_head()
    size = (tmp_path / "a.jsonl").stat().st_size
    tracemalloc.start()
    try:
        assert log.verify() == 3000
        assert tracemalloc.get_traced_memory()[1] < size / 4
    finally:
        tracemalloc.stop()


def test_checking_a_log_that_is_in_use_does_not_report_damage(tmp_path, monkeypatch, capsys):
    from interlock.cli import main
    monkeypatch.setenv("INTERLOCK_AUDIT_KEY", KEY.decode())
    log = AuditLog(str(tmp_path / "a.jsonl"), KEY)
    log.append(tool="read_tag")
    calls, real = [], AuditLog._check

    def busy(self, *arguments):
        calls.append(1)
        if len(calls) == 1:  # what an entry written during the first look causes
            raise AuditError("the log does not end where its head says")
        return real(self, *arguments)
    monkeypatch.setattr(AuditLog, "_check", busy)
    assert main(["audit", str(tmp_path / "a.jsonl")]) == 0 and "[OK]" in capsys.readouterr().out


# --- the registry ---
def test_a_misspelled_restriction_is_an_error_and_not_a_missing_restriction(s):
    data = json.loads((s.folder / "registry.json").read_text())
    data["users"]["omar"]["only"] = {"workordr": ["WO-4471"]}
    (s.folder / "registry.json").write_text(json.dumps(data))
    answer = s.call("get_workorder", {"workorder": "WO-4480"}, s.agent_token("omar"))
    assert answer.is_error and "registry cannot be read" in text(answer)
    # The commands for stopping somebody do not know the policy, and must still work.
    Registry(str(s.folder / "registry.json"), str(s.folder / "stopped")).stop("kill")


# --- tokens and definitions ---
def test_a_token_with_times_as_text_is_turned_away(s):
    now = int(time.time())
    for times in ({"exp": str(now + 300)}, {"iat": str(now)}):
        status, _ = s.http("POST", s.guard_url, s.agent_token(**times), {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert status == 401, times


def test_true_is_not_the_same_definition_as_one(tmp_path):
    pytest.importorskip("mcp")
    from mcp import types

    from interlock.adapters.mcp_guard import ApprovedTools

    def tool(value):
        return types.Tool(name="t", input_schema={"type": "object", "properties": {"x": {"default": value}}})
    ApprovedTools.write(str(tmp_path / "t.json"), [tool(1)])
    approved = ApprovedTools(str(tmp_path / "t.json"))
    assert approved.problem("t", [tool(1)]) is None and approved.problem("t", [tool(True)]).rule == "tool_changed"


# --- the server behind the guard ---
def test_a_server_that_never_finishes_cannot_hold_the_guard(s):
    s.guard._longest = 0.5
    tools = s.plant.tools()
    s.plant.tools = lambda: {**tools, "read_tag": lambda tag: time.sleep(2) or 1.0}
    started = time.monotonic()
    assert s.call("read_tag", {"tag": "TIC-101"}).is_error
    assert time.monotonic() - started < 1.8


def test_an_error_while_closing_does_not_turn_a_finished_change_into_a_failure(s):
    allow(s, CHANGE)
    connect, broken = s.guard._upstream, []

    class Breaks:
        async def __aenter__(self):
            self.real = connect()
            return await self.real.__aenter__()

        async def __aexit__(self, *problem):
            await self.real.__aexit__(*problem)
            if s.plant.changes and not broken:
                broken.append(1)
                raise OSError("the connection did not close cleanly")
    s.guard._upstream = Breaks
    assert not s.call("set_setpoint", CHANGE).is_error and broken
    assert [e["decision"] for e in s.audit.entries()] == ["ALLOW", "DONE"]
