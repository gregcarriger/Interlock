"""Without OpenShell, Docker or a network: the sandbox's client against the real guard, approval service and plant.

These tests say nothing about what OpenShell enforces. Only `lab.py test` does.
"""

import json
import os
import secrets
import subprocess
import sys

import pytest

pytest.importorskip("mcp")
pytest.importorskip("jwt")
from conftest import HERE  # noqa: E402
from examples.plant_mcp import local  # noqa: E402
from lab.plant import ObservedPlant  # noqa: E402

CHANGE = {"tag": "TIC-101", "value": 180}


@pytest.fixture
def s(monkeypatch):
    seen = []
    monkeypatch.setattr(local, "Plant", lambda: ObservedPlant(lambda line: seen.append(json.loads(line))))
    with local.site() as running:
        running.seen = seen
        yield running


def ask(*requests):
    """The client as its own process, as in the sandbox."""
    done = subprocess.run([sys.executable, str(HERE / "client" / "agent.py")], capture_output=True, text=True, timeout=60,
                          input="".join(json.dumps(r) + "\n" for r in requests), env={"PATH": os.environ["PATH"]})
    assert done.returncode == 0, done.stderr
    return [json.loads(line) for line in done.stdout.splitlines()]


def call(s, tool, arguments, **changes):
    return {"op": "call", "url": s.guard_url, "token": s.agent_token(), "tool": tool, "arguments": arguments,
            "trace_id": secrets.token_hex(16), **changes}


def test_one_id_joins_the_client_the_audit_log_and_the_plant(s):
    request = call(s, "read_tag", {"tag": "TIC-101"})
    assert ask(request) == [{"refused": False, "text": "170.0"}]
    assert s.audit.entries()[-1]["trace_id"] == request["trace_id"]
    assert [(o["tool"], o["trace_id"]) for o in s.seen] == [("start", None), ("read_tag", request["trace_id"])]


def test_a_refused_change_never_reaches_the_plant_and_an_approved_one_does_once(s):
    first = call(s, "set_setpoint", CHANGE)
    assert ask(first)[0]["refused"]
    assert not [o for o in s.seen if o["trace_id"] == first["trace_id"]]
    s.approve(s.ask("set_setpoint", CHANGE))
    second, third = call(s, "set_setpoint", CHANGE), call(s, "set_setpoint", CHANGE)
    assert [a["refused"] for a in ask(second, third)] == [False, True]
    assert s.seen[-1]["changes"] == ["TIC-101 set to 180"]


def test_no_answer_does_not_look_like_a_refusal():
    request = {"op": "call", "url": "http://127.0.0.1:9/mcp", "token": "x", "tool": "read_tag", "arguments": {}, "trace_id": "a" * 32}
    answer = ask(request)[0]
    assert "no_answer" in answer and "refused" not in answer


def test_the_timing_run_counts_everything(s):
    answer = ask({"op": "bench", "url": s.guard_url, "token": s.agent_token(), "tool": "read_tag",
                  "arguments": {"tag": "TIC-101"}, "warmup": 2, "count": 5})[0]
    assert len(answer["milliseconds"]) == 5 and answer["refused"] == answer["errors"] == 0


def test_the_token_is_not_in_anything_the_client_or_the_plant_prints(s):
    request = call(s, "get_workorder", {"workorder": "WO-4480"})
    assert request["token"] not in json.dumps([ask(request), s.seen, s.audit.entries()])
