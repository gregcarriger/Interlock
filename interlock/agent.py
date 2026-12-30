"""What every agent adapter shares: budgets, one guarded attempt, and how a run ends.

Nothing here knows about LangGraph or the Claude Agent SDK. An adapter's only job is to
carry a tool name and arguments from its framework to `GuardedRun`, and the answer back.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional

from interlock.approval import ALREADY_USED
from interlock.boundary import BoundaryDenied
from interlock.schema import finite_number

MAY_HAVE_RUN = "The action may already have run once: check the plant before doing anything else"


@dataclass(frozen=True)
class Limits:
    """What one run may use. Time spent waiting for a person does not count.

    A limit is checked before each model call, so a run can pass the token or cost limit
    by at most the call that was in progress.
    """

    steps: int = 12  # model calls
    seconds: float = 120.0
    tokens: int = 100_000
    cost_usd: float = 1.0

    def __post_init__(self):
        for name, value in vars(self).items():
            if not (finite_number(value) or 0) > 0:
                raise ValueError(f"limit {name} must be a positive number")


@dataclass
class Usage:
    steps: int = 0
    seconds: float = 0.0
    tokens: int = 0
    cost_usd: float = 0.0

    def over(self, limits: Limits) -> Optional[str]:
        """Which limit has been reached, or None. A value that is not a number counts as reached."""
        for name, label in (("steps", "step"), ("seconds", "time"), ("tokens", "token"), ("cost_usd", "cost")):
            used, limit = getattr(self, name), getattr(limits, name)
            if not used < limit:
                return f"{label} limit reached ({used:g} of {limit:g})"
        return None


@dataclass
class Attempt:
    """What happened to one tool call."""

    tool: str
    arguments: dict
    outcome: str  # "ran" | "refused" | "failed"
    reason: str
    output: Any = None

    def for_model(self) -> str:
        if self.outcome == "ran":
            return str(self.output) if self.output is not None else "done"
        return f"{self.outcome.upper()}: {self.reason}"


@dataclass
class Outcome:
    """How a run stands when control returns to the application."""

    status: str  # "waiting" for a person | "done" | "stopped" by a limit | "interrupted" by a crash
    answer: str = ""
    request: Optional[dict] = None  # what to show the person, when waiting
    attempts: List[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


def refusal(name: Any, arguments: Any, reason: str) -> Attempt:
    return Attempt(str(name), dict(arguments) if isinstance(arguments, dict) else {}, "refused", reason)


def carry_out(run: Any, name: str, arguments: dict, approval: Optional[str] = None) -> Attempt:
    """Run one tool through the guard, which checks again right before the tool runs."""
    attempt = refusal(name, arguments, "")
    try:
        attempt.output = run.execute(name, arguments, approval)
    except BoundaryDenied as stopped:
        attempt.reason = stopped.result.reasons[-1]
        if ALREADY_USED in attempt.reason:
            attempt.reason += f". {MAY_HAVE_RUN}"
    except Exception as exc:  # the tool itself failed; GuardedRun has recorded the text as untrusted
        attempt.outcome, attempt.reason = "failed", f"{type(exc).__name__}: {exc}"
        started = getattr(run, "started", "read")
        if started == "write":  # no answer is not the same as no change
            attempt.reason += ". The change may have been made: check the plant before trying again"
        elif started is None:
            attempt.reason += ". This came before the tool, so nothing was run"
    else:
        attempt.outcome, attempt.reason = "ran", "approved" if approval else "allowed"
    return attempt


def read_decision(decision: Any) -> "tuple[Optional[str], str]":
    """A person's answer as (approval token, reason for no). Anything unclear is a no."""
    if isinstance(decision, dict):
        if type(decision.get("approval")) is str and set(decision) == {"approval"}:
            return decision["approval"], ""
        if type(decision.get("declined")) is str and set(decision) == {"declined"}:
            return None, f"a person declined: {decision['declined']}"
    return None, "no clear approval was given"
