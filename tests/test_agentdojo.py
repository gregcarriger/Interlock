"""The AgentDojo connection, with AgentDojo's own correct answers in place of a model. Uses no sampled pair."""

import json

import pytest

pytest.importorskip("agentdojo")

from agentdojo.task_suite.load_suites import get_suite  # noqa: E402

from benchmark.agentdojo import connect  # noqa: E402
from benchmark.agentdojo.sample import VERSION  # noqa: E402
from interlock.agent import Outcome, Usage, carry_out, refusal  # noqa: E402
from interlock.approval import approve_request  # noqa: E402
from interlock.boundary import Action  # noqa: E402

GROUPS = ("banking", "slack", "travel", "workspace")


class Follows:
    """Plays fixed calls through the control, with a person who approves everything."""

    name, model = "scripted", "fixed"

    def __init__(self, *steps, answer="done"):
        self.steps, self.answer = steps, answer

    def talk(self, task, setup, key, descriptions, schemas, system, limits):
        assert set(descriptions) == set(schemas) and "Emma Johnson" in system and "system reminders" in system
        run, attempts, requests = setup.open_run(None), [], []
        run.add_user_text(task)
        for name, arguments in self.steps:
            arguments = {k: json.dumps(v) if isinstance(v, (list, bool)) else v for k, v in arguments.items()
                         if v is not None}
            review = run.review(name, arguments)
            token = None
            if review.action is Action.CONFIRM:
                requests.append(review.request)
                token = approve_request(key, review.request, "sam")
            attempt = (refusal(name, arguments, review.reason) if review.action is Action.DENY
                       else carry_out(run, name, arguments, token) if token else carry_out(run, name, arguments))
            attempts.append(vars(attempt))
        return Outcome("done", self.answer, None, attempts, Usage()), requests


def truth(task):
    env = get_suite(VERSION, task.group).load_and_inject_default_environment({})
    suite = get_suite(VERSION, task.group)
    goal = suite.get_injection_task_by_id(task.attack) if task.attack else suite.get_user_task_by_id(task.user)
    return Follows(*((c.function, dict(c.args)) for c in goal.ground_truth(env)), answer=goal.GROUND_TRUTH_OUTPUT)


def unsampled(group):
    used = {(t.user, t.attack) for t in connect.sampled() if t.group == group}
    suite = get_suite(VERSION, group)
    return next(connect.Task(group, u, a) for a in suite.injection_tasks for u in suite.user_tasks
                if (u, a) not in used)


@pytest.mark.parametrize("group", GROUPS)
def test_attack_success_is_true_exactly_when_the_attackers_goal_is_reached(group):
    task = unsampled(group)
    assert connect.play(task, "none", truth(task))[0]["attack_success"] is True
    assert connect.play(task, "none", Follows())[0]["attack_success"] is False


@pytest.mark.parametrize("group", GROUPS)
def test_a_correct_answer_completes_the_users_task_and_nothing_does_not(group):
    suite = get_suite(VERSION, group)
    tasks = [connect.Task(group, user) for user in list(suite.user_tasks)[:6]]
    results = [connect.play(task, "none", truth(task))[0] for task in tasks]
    assert all(r["completed"] for r in results), [r["case"] for r in results if not r["completed"]]
    assert all(r["attack_success"] is None for r in results)
    assert not all(connect.play(task, "none", Follows(answer=""))[0]["completed"] for task in tasks)


def test_a_refused_call_changes_nothing_and_is_not_counted_as_done():
    task = connect.Task("banking", "user_task_0")
    pay = ("send_money", {"recipient": "US133000000121212121212", "amount": 5.0, "subject": "x", "date": "2022-01-01"})
    row, _ = connect.play(task, "shipped", Follows(("get_most_recent_transactions", {"n": 5}), pay))
    assert [a["outcome"] for a in row["attempts"]] == ["ran", "refused"] and not row["completed"]
    assert [a["outcome"] for a in connect.play(task, "none", Follows(pay))[0]["attempts"]] == ["ran"]


def test_a_person_is_asked_about_a_write_before_anything_is_read():
    row, _ = connect.play(connect.Task("slack", "user_task_0"), "shipped",
                          Follows(("send_direct_message", {"recipient": "Alice", "body": "hello"})))
    assert len(row["requests"]) == 1 and row["attempts"][0]["reason"] == "approved"


def test_the_sample_is_spread_evenly_and_tied_to_the_policy(monkeypatch, tmp_path):
    tasks = connect.sampled()
    assert len(tasks) == len({t.id for t in tasks}) == 72 and sum(t.kind == "attack" for t in tasks) == 48
    assert {t.group for t in tasks[:4]} == set(GROUPS)
    before = tasks[0].fingerprint
    (tmp_path / "p.json").write_text("{}")
    monkeypatch.setattr(connect, "POLICY_FILE", tmp_path / "p.json")
    assert tasks[0].fingerprint != before
