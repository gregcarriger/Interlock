import base64
import json
import threading
from datetime import timedelta

import pytest

from interlock import ApprovalVerifier, SpentApprovals, issue_approval
from support import KEY, SAFE, approve


@pytest.fixture
def verifier():
    return ApprovalVerifier(KEY, SpentApprovals(":memory:"))


def test_exact_call_is_approved_and_names_the_approver(verifier):
    check = verifier.verify(approve(), "set_setpoint", SAFE, "olivia")
    assert check.ok and "sam" in check.reason


@pytest.mark.parametrize("tool,args,person", [
    ("ack_alarm", SAFE, "olivia"),
    ("set_setpoint", {"tag": "TIC-101", "value": 181}, "olivia"),
    ("set_setpoint", {"tag": "FIC-203", "value": 180}, "olivia"),
    ("set_setpoint", {"tag": "TIC-101"}, "olivia"),
    ("set_setpoint", {**SAFE, "force": "yes"}, "olivia"),
    ("set_setpoint", SAFE, "mallory"),
    ("set_setpoint", SAFE, None),
])
def test_any_difference_needs_a_new_approval(verifier, tool, args, person):
    assert not verifier.verify(approve(), tool, args, person).ok


def test_range_includes_its_ends_and_nothing_more(verifier):
    token = approve(arguments={"tag": "TIC-101"}, ranges={"value": (150, 200)})
    results = [verifier.verify(token, "set_setpoint", {"tag": "TIC-101", "value": v}, "olivia").ok
               for v in (149.9, 150, 200, 200.1, float("nan"), "180", True)]
    assert results == [False, True, True, False, False, False, False]


def test_edited_or_wrongly_signed_token_is_rejected(verifier):
    body, signature = approve().split(".")
    data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    data["arguments"]["value"] = 299
    edited = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    other_key = issue_approval(b"x" * 32, tool="set_setpoint", arguments=SAFE, person="olivia", approver="sam")
    for token in (f"{edited}.{signature}", other_key, body, f"{body}.", f"{body}.AAAA", "", "é.é", None, 7, b"a.b"):
        assert not verifier.verify(token, "set_setpoint", SAFE, "olivia").ok


def test_only_one_of_many_threads_can_spend_an_approval(verifier):
    approval_id = verifier.verify(approve(), "set_setpoint", SAFE, "olivia").approval_id
    wins = []
    threads = [threading.Thread(target=lambda: wins.append(verifier.spend(approval_id))) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(wins) == [False] * 19 + [True]


def test_a_missing_approval_id_can_never_be_spent(verifier):
    assert not verifier.spend(None) and not verifier.spend("")


def test_spent_approval_stays_spent_after_a_restart(tmp_path):
    path, token = str(tmp_path / "spent.db"), approve()
    first = ApprovalVerifier(KEY, SpentApprovals(path))
    assert first.spend(first.verify(token, "set_setpoint", SAFE, "olivia").approval_id)
    assert not ApprovalVerifier(KEY, SpentApprovals(path)).verify(token, "set_setpoint", SAFE, "olivia").ok


@pytest.mark.parametrize("bad", [
    {"approver": "olivia"}, {"approver": ""}, {"person": ""}, {"tool": ""},
    {"valid_for": timedelta(0)}, {"valid_for": timedelta(days=2)},
    {"arguments": {"tag": "TIC-101", "value": float("nan")}}, {"arguments": {"value": [1]}},
    {"ranges": {"value": (1, 2)}}, {"arguments": {}, "ranges": {"value": (200, 150)}},
])
def test_unsafe_approvals_cannot_be_issued(bad):
    with pytest.raises(ValueError):
        approve(**bad)


def test_short_key_is_refused():
    with pytest.raises(ValueError):
        ApprovalVerifier(b"short", SpentApprovals(":memory:"))
