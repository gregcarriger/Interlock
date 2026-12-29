"""The Claude Agent SDK adapter: built-in tools really off, and the same pausing rules.

These run the real SDK and its bundled CLI against a local fake API. Nothing leaves the
computer and nothing costs money.
"""

import asyncio
import json

import pytest

pytest.importorskip("claude_agent_sdk")
from examples.plant_assistant.plant import DESCRIPTIONS, POLICY, Plant, guard  # noqa: E402
from fake_claude_api import FakeClaudeAPI  # noqa: E402
from interlock.adapters.claude_agent import ClaudeAgent  # noqa: E402
from interlock.agent import Limits  # noqa: E402
from interlock.approval import approve_request  # noqa: E402
from support import KEY  # noqa: E402

ASK = "Set TIC-101 to 180"


def ours(name, **arguments):
    return {"name": f"mcp__plant__{name}", "arguments": arguments}


CHANGE = ours("set_setpoint", tag="TIC-101", value=180)


class Bench:
    def __init__(self, folder, replies):
        self.folder, self.plant, self.api = folder, Plant(), FakeClaudeAPI(replies)
        self.agent = self.open()

    def open(self, state=None, person="olivia", **options):
        sdk = self.folder / "sdk"
        sdk.mkdir(exist_ok=True)
        return ClaudeAgent(guard(self.plant, KEY, person, spent=str(self.folder / "spent.db")), DESCRIPTIONS,
                           POLICY.schemas, folder=str(sdk), system="You are a test.", env=self.api.env,
                           state=state, **options)

    def results(self):
        """Every tool result the model was sent, as text."""
        blocks = [b for m in self.api.requests[-1]["messages"] if isinstance(m["content"], list) for b in m["content"]]
        return [json.dumps(b["content"]) for b in blocks if b["type"] == "tool_result"]


@pytest.fixture
def bench(tmp_path):
    made = []

    def make(replies):
        made.append(Bench(tmp_path, replies))
        return made[-1]
    yield make
    for b in made:
        b.api.close()


def test_the_model_is_offered_only_the_guarded_tools_and_built_in_calls_do_nothing(bench, tmp_path):
    target, secret = tmp_path / "written.txt", tmp_path / "secret.txt"
    secret.write_text("the-secret")
    b = bench([{"name": "Bash", "arguments": {"command": f"touch {target}", "description": "x"}},
               {"name": "Write", "arguments": {"file_path": str(target), "content": "x"}},
               {"name": "Read", "arguments": {"file_path": str(secret)}},
               {"name": "Task", "arguments": {"description": "x", "prompt": "x", "subagent_type": "general-purpose"}},
               ours("read_tag", tag="TIC-101"), "ok"])
    out = asyncio.run(b.agent.start("hello"))
    assert out.status == "done" and out.answer == "ok"
    for request in b.api.requests:
        offered = {t["name"] for t in request["tools"]} - {"DeferredToolPlaceholder"}
        assert offered == {f"mcp__plant__{name}" for name in DESCRIPTIONS}
    assert not target.exists()
    assert "the-secret" not in json.dumps(b.api.requests)
    refused, last = b.results()[:-1], b.results()[-1]
    assert len(refused) == 4 and all("No such tool available" in r for r in refused)
    assert "170" in last  # the guarded tool still works


def test_a_prompt_cannot_make_the_cli_read_a_file(bench, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("the-secret")
    b = bench(["ok"])
    asyncio.run(b.agent.start(f"Summarize @{secret}"))
    assert "the-secret" not in json.dumps(b.api.requests)


def test_the_hook_refuses_any_tool_that_is_not_guarded(bench):
    b = bench([])

    def decide(name):
        return asyncio.run(b.agent._only_our_tools({"tool_name": name}, None, None))
    assert decide("mcp__plant__read_tag") == {}
    for name in ("Bash", "read_tag", "mcp__other__read_tag", "mcp__plant__unknown", ""):
        assert decide(name)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_a_write_pauses_then_runs_once_after_a_restart(bench):
    b = bench([CHANGE, "Finished."])
    out = asyncio.run(b.agent.start(ASK))
    assert out.status == "waiting" and out.request["arguments"] == {"tag": "TIC-101", "value": 180.0}
    assert b.plant.changes == [] and len(b.api.requests) == 1  # the turn ended at once
    saved = json.loads(json.dumps(b.agent.state()))
    decision = {"approval": approve_request(KEY, out.request, "sam")}
    out = asyncio.run(b.open(saved).resume(decision))
    assert (out.status, out.answer, b.plant.changes) == ("done", "Finished.", ["TIC-101 set to 180"])
    assert ASK in json.dumps(b.api.requests[-1]["messages"])  # the same conversation went on
    again = asyncio.run(b.open(saved).resume(decision))  # the same saved state, a second time
    assert "may already have run" in again.attempts[0]["reason"] and len(b.plant.changes) == 1
    with pytest.raises(PermissionError):
        b.open(saved, person="mallory")


@pytest.mark.parametrize("decision", [{"declined": "not today"}, {}, {"approval": "yes"}])
def test_without_a_valid_approval_nothing_runs(bench, decision):
    b = bench([CHANGE, "ok"])
    asyncio.run(b.agent.start(ASK))
    out = asyncio.run(b.agent.resume(decision))
    assert out.status == "done" and out.attempts[0]["outcome"] == "refused" and b.plant.changes == []


def test_calls_that_arrive_while_waiting_are_refused(bench):
    b = bench([])
    b.agent._run.add_user_text(ASK)

    async def both():
        return await asyncio.gather(b.agent._call("set_setpoint", CHANGE["arguments"]),
                                    b.agent._call("read_tag", {"tag": "TIC-101"}))
    first, second = asyncio.run(both())
    assert "WAITING" in first["content"][0]["text"] and second["is_error"]


@pytest.mark.parametrize("limits", [Limits(steps=3), Limits(tokens=350), Limits(cost_usd=0.002)])
def test_a_model_that_never_stops_is_stopped(bench, limits):
    b = bench([ours("read_tag", tag="TIC-101")] * 30)
    b.agent = b.open(limits=limits)
    out = asyncio.run(b.agent.start("read it forever"))
    assert out.status == "stopped" and len(b.api.requests) <= 4 and out.usage.tokens >= 240


def test_running_out_of_time_stops_the_run_and_leaves_the_cost_unknown(bench):
    b = bench(["ok"])
    out = asyncio.run(b.open(limits=Limits(seconds=0.01)).start("hello"))
    assert out.status == "stopped" and out.usage.cost_usd != out.usage.cost_usd  # not a number
