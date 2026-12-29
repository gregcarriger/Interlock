"""One place that knows how approvals are issued, so the regression tests don't have to."""

from interlock import (ActionBoundary, ApprovalVerifier, Provenance, SpentApprovals, ToolCall,
                       issue_approval)

OPERATOR = Provenance.OPERATOR_AUTHENTICATED
SAFE = {"tag": "TIC-101", "value": 180}
KEY = b"test-key-for-the-test-suite-only"  # 32 bytes


def boundary(policy=None, current=170.0, **kwargs):
    kwargs.setdefault("approvals", ApprovalVerifier(KEY, SpentApprovals(":memory:")))
    return ActionBoundary(policy, read_current=lambda tag: current, **kwargs)


def approve(tool="set_setpoint", arguments=None, ranges=None, person="olivia", approver="sam", **kwargs):
    return issue_approval(KEY, tool=tool, arguments=SAFE if arguments is None else arguments,
                          ranges=ranges, person=person, approver=approver, **kwargs)


def decide(tool, args, *, matching=False, policy=None, context="", provenance=OPERATOR, current=170.0, **kwargs):
    """Decision for an authenticated operator who holds a valid approval.

    By default the approval is for one change: TIC-101 to between 150 and 200.
    matching=True issues an approval for this exact call, so only the rule under
    test can stop it.
    """
    token = approve(tool, args) if matching else approve(arguments={"tag": "TIC-101"}, ranges={"value": (150, 200)})
    call = ToolCall(tool, args, context=context, provenance=provenance, authorization=token, person="olivia")
    return boundary(policy, current, **kwargs).evaluate(call).action.value
