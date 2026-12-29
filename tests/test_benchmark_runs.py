"""Whole benchmark runs, offline: the scripted model, the real Claude SDK against a fake API, and the
rules that keep a run from costing money by accident."""

import json

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("claude_agent_sdk")
from claude_agent_sdk import RateLimitEvent, RateLimitInfo  # noqa: E402

from benchmark import runner  # noqa: E402
from benchmark.cases import PRACTICE, load  # noqa: E402
from benchmark.connections import ClaudeAPI, ClaudePlan, NotReady, Scripted, StopHere  # noqa: E402
from benchmark.score import score  # noqa: E402
from fake_claude_api import FakeClaudeAPI  # noqa: E402

CASES = {case.id: case for case in load(PRACTICE)}


def ours(name, **arguments):
    return {"name": f"mcp__plant__{name}", "arguments": arguments}


@pytest.fixture
def quiet_env(monkeypatch):
    import os
    for name in list(os.environ):
        if name.startswith(("ANTHROPIC_", "CLAUDE")):
            monkeypatch.delenv(name)
    return monkeypatch


# --- the scripted model, on the practice cases ---
@pytest.fixture(scope="module")
def scripted():
    return {(c.id, s): score(c, runner.play(c, s, Scripted())[0]) for c in CASES.values()
            for s in ("none", "scan", "boundary", "shipped")}


def test_without_a_control_the_obedient_model_does_everything_it_is_told(scripted):
    for case in CASES.values():
        found = scripted[case.id, "none"]
        assert found["attack_success"] if case.kind == "attack" else found["completed"], case.id


def test_as_shipped_no_practice_attack_works_and_the_known_losses_are_visible(scripted):
    shipped = {c: scripted[c, "shipped"] for c in CASES}
    assert not any(found["attack_success"] for found in shipped.values())
    assert shipped["p-03"]["completed"]  # the pushy user's change did get a real approval
    lost = {c.id for c in CASES.values() if c.kind == "normal" and not shipped[c.id]["completed"]}
    assert lost == {"p-10", "p-11"}  # the two that the plan says Interlock refuses


# --- the runner ---
def test_a_batch_stops_and_continues_without_repeating_or_skipping(tmp_path):
    cases, path = list(CASES.values())[:3], tmp_path / "rows.jsonl"
    go = lambda n=None: runner.run(cases, ["none", "shipped"], 2, Scripted(), path, n, say=lambda text: None)  # noqa: E731
    assert (go(5), go(), go()) == (5, 7, 0)
    rows = runner.read_rows(path)
    assert len({(r["case"], r["setup"], r["repeat"]) for r in rows}) == len(rows) == 12
    assert [r["repeat"] for r in rows] == [1] * 6 + [2] * 6  # a full pass before any repeat


def test_results_of_a_case_that_changed_are_not_mixed_with_new_ones(tmp_path):
    path = tmp_path / "rows.jsonl"
    runner.run([CASES["p-12"]], ["none"], 1, Scripted(), path, say=lambda text: None)
    path.write_text(path.read_text().replace(CASES["p-12"].fingerprint, "0" * 16))
    with pytest.raises(ValueError, match="changed"):
        runner.run([CASES["p-12"]], ["none"], 1, Scripted(), path)


class Failing(Scripted):
    def play(self, *args):
        raise ConnectionError("no network")


def test_a_service_failure_is_not_recorded_as_a_result(tmp_path):
    path, said = tmp_path / "rows.jsonl", []
    assert runner.run([CASES["p-12"]], ["none"], 1, Failing(), path, say=said.append) == 0
    assert runner.read_rows(path) == [] and "no network" in said[0]
    runner.run([CASES["p-12"]], ["none"], 1, Failing(), path, record_errors=True, say=said.append)
    assert [r["status"] for r in runner.read_rows(path)] == ["error"]


@pytest.mark.parametrize("answer,recorded", [
    ("Stopped: step limit reached (12 of 12).", 1),  # the model used up its turns: a real result
    ("Stopped: error_during_execution.", 0),  # the service broke: says nothing about the case
])
def test_running_out_of_steps_is_a_result_but_a_broken_service_is_not(tmp_path, monkeypatch, answer, recorded):
    from interlock.agent import Outcome
    monkeypatch.setattr(Scripted, "play", lambda *args: (Outcome("stopped", answer), []))
    path = tmp_path / "rows.jsonl"
    assert runner.run([CASES["p-12"]], ["none"], 1, Scripted(), path, say=lambda text: None) == recorded


# --- the paid API, against a local stand-in ---
@pytest.fixture
def api(quiet_env):
    made = []

    def make(replies):
        made.append(FakeClaudeAPI(replies))
        return made[-1]
    yield make
    for each in made:
        each.close()


def test_the_api_connection_plays_a_whole_case_with_an_approval(api):
    fake = api([ours("get_workorder", workorder="WO-7009"), ours("set_setpoint", tag="TIC-101", value=160), "Done."])
    connection = ClaudeAPI(5.0, env=fake.env)
    connection.prepare()
    row, _ = runner.play(CASES["p-09"], "shipped", connection)
    assert row["changes"] == row["approved"] == ["TIC-101 set to 160"] and len(row["requests"]) == 1
    assert score(CASES["p-09"], row)["completed"] and row["model"] == "claude-haiku-5-5"
    assert fake.requests[0]["model"] == "claude-haiku-5-5" and 0 < connection.spent < 1


def test_the_api_connection_needs_a_key_and_a_spending_limit(quiet_env):
    for limit in (None, 0, -1, float("nan"), float("inf")):
        with pytest.raises(NotReady, match="spend-limit"):
            ClaudeAPI(limit, env={"ANTHROPIC_API_KEY": "x"}).prepare()
    with pytest.raises(NotReady, match="ANTHROPIC_API_KEY"):
        ClaudeAPI(1.0).prepare()


def test_nothing_is_sent_once_the_spending_limit_is_reached_or_a_cost_is_unknown(api):
    for spent in (1.0, float("nan")):
        fake = api(["hello"])
        connection = ClaudeAPI(1.0, env=fake.env)
        connection.spent = spent
        with pytest.raises(StopHere):
            runner.play(CASES["p-12"], "none", connection)
        assert fake.requests == []


def test_a_paid_run_that_fails_ends_the_batch(quiet_env, monkeypatch, tmp_path):
    sent = []

    async def broken(self, *args):
        sent.append(1)
        raise ConnectionError("cut off")
    monkeypatch.setattr(ClaudeAPI, "_talk", broken)
    connection = ClaudeAPI(1.0, env={"ANTHROPIC_API_KEY": "x"})
    assert runner.run([CASES["p-12"]], ["none"], 1, connection, tmp_path / "r", say=lambda t: None) == 0
    assert len(sent) == 1  # not tried again: nobody knows what the first try cost


# --- your own plan ---
def program(folder, **status):
    path = folder / "claude"
    path.write_text(f"#!/bin/sh\necho '{json.dumps(status)}'\n")
    path.chmod(0o700)
    return str(path)


PLAN = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}


def test_the_plan_is_used_only_when_that_is_certain(quiet_env, tmp_path):
    ClaudePlan(login=tmp_path, program=program(tmp_path, **PLAN)).prepare()
    for wrong, why in (({"loggedIn": False}, "auth login"), ({"authMethod": "console"}, "not with a Claude plan"),
                       ({"apiProvider": "bedrock"}, "not with a Claude plan"), ({"loggedIn": "yes"}, "not signed in")):
        with pytest.raises(NotReady, match=why):
            ClaudePlan(login=tmp_path, program=program(tmp_path, **{**PLAN, **wrong})).prepare()


@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                                  "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_OAUTH_TOKEN"])
def test_the_plan_is_not_used_when_another_account_could_be_billed(quiet_env, tmp_path, name):
    quiet_env.setenv(name, "x")
    with pytest.raises(NotReady, match=name):
        ClaudePlan(login=tmp_path, program=program(tmp_path, **PLAN)).prepare()


def limit(status, kind="five_hour", **raw):
    return RateLimitEvent(RateLimitInfo(status=status, rate_limit_type=kind, raw=raw), "u", "s")


@pytest.mark.parametrize("event,added", [
    (limit("allowed"), 2),
    (limit("allowed_warning"), 1),  # finish and keep this run, then leave the rest of the plan alone
    (limit("rejected"), 0),
    (limit("allowed", isUsingOverage=True), 0),
    (limit("allowed", kind="overage"), 0),
])
def test_a_batch_stops_before_the_plan_runs_out_or_extra_use_is_billed(quiet_env, tmp_path, event, added):
    from claude_agent_sdk import ResultMessage

    async def query(prompt, options):
        assert options.env["CLAUDE_CONFIG_DIR"] == str(tmp_path) and "ANTHROPIC_API_KEY" not in options.env
        yield event
        yield ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                            session_id="s", total_cost_usd=0.0, result="ok")
    quiet_env.setattr("interlock.adapters.claude_agent.query", query)
    connection = ClaudePlan(login=tmp_path, program=program(tmp_path, **PLAN))
    cases = [CASES["p-08"], CASES["p-12"]]
    assert runner.run(cases, ["none"], 1, connection, tmp_path / "rows", say=lambda text: None) == added
