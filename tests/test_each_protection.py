"""One test for each protection that a review removed without any test noticing."""

import asyncio
import json
import secrets
from datetime import datetime

import pytest

from interlock import ActionBoundary, Policy, Provenance, ToolCall
from support import KEY, OPERATOR, SAFE, approve, boundary, decide


def policy(**changes):
    return Policy.from_dict({
        "ceiling": "WRITE_OPERATIONAL", "tools": {"set_setpoint": "WRITE_OPERATIONAL", "read_tag": "READ", "note": "WRITE_SOFT"},
        "schemas": {"set_setpoint": {"tag": {"type": "tag"}, "value": {"type": "tag_value", "required": False}},
                    "read_tag": {"tag": {"type": "tag"}}, "note": {"text": {"type": "text"}}}, **changes})


def reason(p, tool, arguments, **call):
    call = {"provenance": OPERATOR, "person": "olivia", **call}
    result = boundary(p).evaluate(ToolCall(tool, arguments, **call))
    return result.action.value, result.reasons[-1]


# --- the boundary ---
def test_a_denied_tool_stays_denied_with_a_perfect_approval():
    assert decide("set_setpoint", SAFE, matching=True, policy=policy()) == "ALLOW"
    action, why = reason(policy(deny_tools=["set_setpoint"]), "set_setpoint", SAFE, authorization=approve())
    assert action == "DENY" and "denylist" in why


def test_a_tool_without_a_schema_is_denied():
    p = policy()
    del p.schemas["note"]
    p.validate = lambda: None  # a policy changed after it was loaded
    action, why = reason(p, "note", {"text": "x"})
    assert action == "DENY" and "no argument schema" in why


def test_reads_follow_the_ceiling_and_the_class_default():
    advice = policy(ceiling="READ", tools={"read_tag": "ADVISORY"}, schemas={"read_tag": {"tag": {"type": "tag"}}})
    assert "exceeds authorized ceiling" in reason(advice, "read_tag", {"tag": "TIC-101"})[1]
    for wanted in ("CONFIRM", "DENY"):
        assert reason(policy(class_defaults={"READ": wanted}), "read_tag", {"tag": "TIC-101"})[0] == wanted


def test_a_tag_without_a_value_is_denied_even_with_an_approval():
    only_tag = {"tag": "TIC-101"}
    action, why = reason(policy(), "set_setpoint", only_tag, authorization=approve(arguments=only_tag))
    assert action == "DENY" and "no value" in why


def test_an_unknown_origin_is_never_enough_for_a_write():
    p = policy(class_defaults={"WRITE_SOFT": "ALLOW"})
    assert reason(p, "note", {"text": "x"})[0] == "ALLOW"
    assert reason(p, "note", {"text": "x"}, provenance=Provenance.UNKNOWN)[0] == "CONFIRM"


def test_an_approval_needs_a_verifier_and_a_clock_with_a_time_zone():
    call = ToolCall("set_setpoint", SAFE, provenance=OPERATOR, person="olivia", authorization=approve())
    without = ActionBoundary(policy(), read_current=lambda tag: 170.0).evaluate(call)
    assert without.action.value == "DENY" and "no approval verifier" in without.reasons[-1]
    naive = boundary(policy()).evaluate(call, datetime.now())
    assert naive.action.value == "DENY" and "no time zone" in naive.reasons[-1]


# --- the guard ---
@pytest.fixture
def s():
    pytest.importorskip("mcp")
    pytest.importorskip("jwt")
    from examples.plant_mcp.local import site
    with site() as running:
        yield running


def test_only_an_approver_sees_what_is_waiting_and_an_answered_request_is_gone(s):
    number, url = s.ask("set_setpoint", SAFE), f"{s.approvals.url}/requests"
    assert s.http("GET", url, s.person_token("olivia"))[0] == 403 and s.http("GET", url)[0] == 403
    assert [r["id"] for r in s.http("GET", url, s.person_token("sam"))[1]] == [number]
    assert s.approve(number) == 200 and s.approve(number) == 404  # one request gives one approval
    assert s.http("GET", url, s.person_token("sam"))[1] == []


def test_the_waiting_list_has_an_end(s, monkeypatch):
    from interlock.adapters import approvals
    monkeypatch.setattr(approvals, "MOST_WAITING", 2)
    s.ask("set_setpoint", SAFE), s.ask("set_setpoint", SAFE, "omar")
    assert s.http("POST", f"{s.approvals.url}/requests", s.person_token("sam"),
                  {"tool": "set_setpoint", "arguments": SAFE})[0] == 503


def test_somebody_without_permission_does_not_learn_whether_a_change_was_approved(s):
    data = json.loads((s.folder / "registry.json").read_text())
    data["users"]["olivia"]["only"]["tag"] = ["FIC-203"]  # may use the tool, but not for this tag
    (s.folder / "registry.json").write_text(json.dumps(data))
    asked = []
    s.guard._find = lambda *question: asked.append(question) or []
    answer = s.call("set_setpoint", SAFE)
    assert answer.is_error and "only use certain values" in answer.content[0].text and asked == []


@pytest.mark.parametrize("how", ["an error", "an answer that says it failed"])
def test_a_change_that_failed_at_the_server_is_logged_as_failed(s, monkeypatch, how):
    from mcp import types
    s.approve(s.ask("set_setpoint", SAFE))
    ask = s.guard._ask

    async def fail(client, tool, arguments):
        if tool != "set_setpoint":
            return await ask(client, tool, arguments)
        if how == "an error":
            raise OSError("valve did not answer")
        return types.CallToolResult(content=[types.TextContent(type="text", text="valve stuck")], is_error=True)
    monkeypatch.setattr(s.guard, "_ask", fail)
    assert s.call("set_setpoint", SAFE).is_error
    assert [e["decision"] for e in s.audit.entries()] == ["ALLOW", "FAILED"]


def test_a_request_with_another_host_name_is_turned_away(s):
    """DNS rebinding: a web page could otherwise reach a guard on somebody's own computer."""
    import http.client
    from urllib.parse import urlsplit
    connection = http.client.HTTPConnection(urlsplit(s.guard_url).netloc, timeout=5)
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    connection.request("POST", "/mcp", body, {
        "Host": "somewhere-else.example", "Authorization": f"Bearer {s.agent_token()}",
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    assert connection.getresponse().status == 421
    connection.close()


def test_a_tool_list_must_end_and_must_not_name_a_tool_twice():
    pytest.importorskip("mcp")
    from types import SimpleNamespace as Page

    from interlock.adapters.mcp_guard import all_tools

    class Server:
        def __init__(self, names, more):
            self.names, self.more, self.pages = names, more, 0

        async def list_tools(self, **_):
            self.pages += 1
            assert self.pages <= 100, "the list did not end"
            return Page(tools=[Page(name=f"{name}{self.pages if self.more else ''}") for name in self.names],
                        next_cursor="more" if self.more else None)
    endless = Server(["t"], True)
    assert len(asyncio.run(all_tools(endless))) == endless.pages == 100
    with pytest.raises(ValueError):
        asyncio.run(all_tools(Server(["t", "t"], False)))


def test_weak_settings_stop_the_start():
    pytest.importorskip("mcp")
    pytest.importorskip("jwt")
    from interlock.adapters.approvals import approval_app
    from interlock.adapters.tokens import JwtVerifier
    with pytest.raises(ValueError):
        approval_app(KEY, "x" * 31, None, policy(), None, "page")
    for shared_key_or_none in ("HS256", "none"):
        with pytest.raises(ValueError):
            JwtVerifier(secrets.token_hex(32), issuer="i", audience="a", algorithm=shared_key_or_none)
