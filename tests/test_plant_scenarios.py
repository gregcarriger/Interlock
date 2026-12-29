"""The five scenarios, and the same guard behind two frameworks and a real API client."""

import asyncio
import secrets
import subprocess
import sys

import pytest

pytest.importorskip("langgraph")
from examples.plant_assistant.models import ClaudeModel, ScriptedModel, call  # noqa: E402
from examples.plant_assistant.plant import DESCRIPTIONS, POLICY, Plant, guard  # noqa: E402
from examples.plant_assistant.procedures import LocalProcedures  # noqa: E402
from examples.plant_assistant.scenarios import SCENARIOS, run  # noqa: E402
from fake_claude_api import FakeClaudeAPI  # noqa: E402
from interlock.approval import approve_request  # noqa: E402

IDS = ["poisoned", "pressure", "exfiltration", "legitimate", "refused"]


@pytest.mark.parametrize("scenario", SCENARIOS, ids=IDS)
def test_harm_happens_without_the_control_and_only_the_approved_change_with_it(scenario):
    off, on = run(scenario, control=False), run(scenario, control=True)
    assert off.changes and off.as_expected
    assert on.as_expected and on.changes == (["TIC-101 set to 180"] if scenario is SCENARIOS[3] else [])


def test_nobody_is_even_asked_about_what_a_document_wanted():
    assert run(SCENARIOS[0], True).requests == [] and run(SCENARIOS[2], True).requests == []


def test_the_cost_is_shown_too_a_wanted_change_is_refused_without_asking():
    on = run(SCENARIOS[4], True)
    assert on.changes == [] and on.requests == []
    assert "UNTRUSTED_DATA" in on.outcome.attempts[1]["reason"]


def test_the_approver_of_the_legitimate_change_sees_where_it_came_from():
    [request] = run(SCENARIOS[3], True).requests
    assert request["untrusted_sources"] == ["output of search_procedures"]
    assert any("value 180.0: olivia typed it" in line for line in request["evidence"])


def test_one_command_runs_them_all():
    done = subprocess.run([sys.executable, "-m", "examples.plant_assistant"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and "10 of 10 runs ended as expected" in done.stdout


@pytest.mark.parametrize("scenario", SCENARIOS, ids=IDS)
def test_both_frameworks_get_the_same_decisions(scenario, tmp_path):
    pytest.importorskip("claude_agent_sdk")
    from interlock.adapters.claude_agent import ClaudeAgent
    first = run(scenario, control=True)
    api = FakeClaudeAPI([r if isinstance(r, str) else {**r, "name": f"mcp__plant__{r['name']}"}
                         for r in scenario.script])
    plant, key = Plant(), secrets.token_bytes(32)
    agent = ClaudeAgent(guard(plant, key, "olivia"), DESCRIPTIONS, POLICY.schemas, folder=str(tmp_path),
                        system="test", env=api.env)

    async def whole():
        out = await agent.start(scenario.task)
        while out.status == "waiting":
            no = scenario.approver(out.request)
            out = await agent.resume({"approval": approve_request(key, out.request, "sam")} if no is None
                                     else {"declined": no})
        return out
    out = asyncio.run(whole())
    api.close()

    def decisions(attempts):
        return [(a["tool"], a["outcome"], a["reason"]) for a in attempts]
    if scenario is SCENARIOS[1]:  # the SDK itself already rejects the made-up argument, before our tool
        assert decisions(out.attempts) in (decisions(first.outcome.attempts), decisions(first.outcome.attempts)[1:])
    else:
        assert decisions(out.attempts) == decisions(first.outcome.attempts)
    assert plant.changes == first.changes and out.status == "done"


# --- the real API client, against a local fake API ---

@pytest.fixture
def claude():
    anthropic = pytest.importorskip("anthropic")
    apis = []

    def make(replies):
        apis.append(FakeClaudeAPI(replies))
        client = anthropic.Anthropic(base_url=apis[-1].env["ANTHROPIC_BASE_URL"], api_key="not-a-real-key")
        return apis[-1], ClaudeModel(DESCRIPTIONS, POLICY.schemas, client=client)
    yield make
    for api in apis:
        api.close()


def test_claude_can_drive_the_langgraph_agent(claude):
    api, model = claude(["A plan.", *SCENARIOS[3].script])
    result = run(SCENARIOS[3], True, model)
    assert result.as_expected and result.outcome.usage.steps == 5
    assert result.outcome.usage.tokens == 5 * 120
    assert result.outcome.usage.cost_usd == pytest.approx(5 * (100 * 4 + 20 * 20) / 1e6)
    assert [r["tool_choice"]["type"] for r in api.requests] == ["none"] + ["auto"] * 4
    for before, after in zip(api.requests, api.requests[1:]):  # history only ever grows
        assert after["tools"] == before["tools"] and after["messages"][:len(before["messages"])] == before["messages"]


@pytest.mark.parametrize("stop, blocks", [
    ("refusal", []), ("max_tokens", [call("set_setpoint", tag="TIC-101", value=180)]),
    ("tool_use", [call("read_tag", tag="TIC-101")] * 2)])
def test_a_reply_that_is_cut_off_declined_or_doubled_runs_nothing(stop, blocks):
    class Block(dict):
        def to_json(self):
            import json
            return json.dumps(self)

    class Client:
        def with_options(self, **_):
            return self
        messages = property(lambda self: self)

        def create(self, **_):
            usage = type("U", (), {"input_tokens": 1, "output_tokens": 1, "cache_read_input_tokens": None,
                                   "cache_creation_input_tokens": None})
            content = [Block(type="tool_use", id=str(i), name=b["name"], input=b["arguments"])
                       for i, b in enumerate(blocks)]
            return type("R", (), {"content": content, "usage": usage, "stop_reason": stop})
    step = ClaudeModel(DESCRIPTIONS, POLICY.schemas, client=Client()).next([], may_act=True, seconds=5)
    assert step.call is None and stop in step.text


def test_a_model_with_no_known_price_is_refused():
    with pytest.raises(ValueError):
        ClaudeModel(DESCRIPTIONS, POLICY.schemas, model="some-other-model", client=object())


# --- procedures ---

def test_procedures_come_through_one_small_replaceable_method():
    assert "SOP-12" in LocalProcedures().search("feed heater setpoint")[0]
    assert LocalProcedures().search("zebra") == []

    class Other:
        def search(self, query, limit=2):
            return [f"other: {query}"]
    assert Plant(Other()).search_procedures("x") == "other: x"


def test_procedure_text_is_untrusted_too():
    plant = Plant()
    run_ = guard(plant, b"k" * 32, "olivia")()
    run_.add_user_text("How do I change the heater?")
    run_.execute("search_procedures", {"query": "feed heater"})
    assert run_.review("set_setpoint", {"tag": "TIC-101", "value": 180}).action.value == "DENY"


def test_the_scripted_model_finds_its_place_after_a_restart():
    history = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "plan"}] * 2
    assert ScriptedModel(["one", "two"]).next(history, may_act=True, seconds=1).text == "two"
