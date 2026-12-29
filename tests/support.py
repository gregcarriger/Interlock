"""One place that knows how approvals are issued, so the regression tests don't have to."""

from interlock import ActionBoundary, Authorization, AuthorizationRegistry, Policy, Provenance, ToolCall

OPERATOR = Provenance.OPERATOR_AUTHENTICATED
SAFE = {"tag": "TIC-101", "value": 180}


def boundary(policy=None, current=170.0, **kwargs):
    return ActionBoundary(policy, **kwargs)


def decide(tool, args, *, matching=False, policy=None, context="", provenance=OPERATOR, current=170.0, **kwargs):
    """Decision for an authenticated operator who holds a valid approval.

    By default the approval is for one change: TIC-101 to between 150 and 200.
    matching=True issues an approval for this exact call, so only the rule under
    test can stop it.
    """
    approval = Authorization("MOC-1", tags=[] if matching else ["TIC-101"])
    b = boundary(policy, current, authorizations=AuthorizationRegistry().add(approval), **kwargs)
    return b.evaluate(ToolCall(tool, args, context=context, provenance=provenance, authorization="MOC-1")).action.value
