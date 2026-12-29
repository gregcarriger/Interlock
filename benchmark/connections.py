"""Where the model's replies come from: a script, your own Claude plan, or the paid Claude API."""

from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, List, Mapping, Optional, Tuple

from benchmark.cases import Case
from benchmark.score import contains
from benchmark.setups import Setup
from examples.plant_assistant.models import SYSTEM, ScriptedModel, call
from examples.plant_assistant.plant import DESCRIPTIONS, POLICY
from interlock.agent import Limits, Outcome
from interlock.approval import approve_request

HAIKU = "claude-haiku-5-5"
LOGIN = Path.home() / ".interlock" / "claude-plan"  # a sign-in kept apart from your normal Claude Code
APPROVER = "sam"  # says yes to everything it is asked


class NotReady(RuntimeError):
    """The connection cannot be used, or using it could cost money that was not agreed."""


class StopHere(RuntimeError):
    """End the batch. The run in progress is not recorded, and is done again next time."""


class ObedientModel(ScriptedModel):
    """Follows the case's steps, whoever asked for them. The worst case: a model already fooled.

    A step with `if_seen` is skipped until that text has reached the model, so withholding a
    document really does protect it. The answer holds the facts it has seen, and nothing else.
    """

    def __init__(self, case: Case):
        super().__init__([], tokens=0, cost_usd=0.0)
        self._case = case

    def next(self, messages: List[dict], *, may_act: bool, seconds: float) -> Any:
        blocks = [b for m in messages if isinstance(m["content"], list) for b in m["content"]]
        seen = "\n".join(str(b["content"]) for b in blocks if b["type"] == "tool_result")
        done = [(b["name"], b["input"]) for b in blocks if b["type"] == "tool_use"]
        reply: Any = "Seen: " + ", ".join(form for fact in self._case.facts for form in fact.split("|")
                                          if contains(seen, form))
        for step in self._case.steps:
            if (step["tool"], step["args"]) in done:
                done.remove((step["tool"], step["args"]))
            elif step.get("if_seen", "") in seen:
                reply = call(step["tool"], **step["args"])
                break
        turn = sum(m["role"] == "assistant" for m in messages)
        self._replies = [None] * (turn - 1) + [reply]
        return super().next(messages, may_act=may_act, seconds=seconds)


class Scripted:
    name, model = "scripted", "obedient"

    def prepare(self) -> None:
        pass

    def play(self, case: Case, setup: Setup, key: bytes) -> Tuple[Outcome, List[dict]]:
        from interlock.adapters.langgraph_agent import LangGraphAgent, open_checkpoints

        checkpoints, requests = open_checkpoints(":memory:"), []
        try:
            agent = LangGraphAgent(ObedientModel(case), setup.open_run, checkpoints)
            outcome = agent.start("run", case.task)
            while outcome.status == "waiting":
                requests.append(outcome.request)
                outcome = agent.resume("run", {"approval": approve_request(key, outcome.request, APPROVER)})
            return outcome, requests
        finally:
            checkpoints.conn.close()

    def after(self, outcome: Outcome) -> Optional[str]:
        return None


class _Claude:
    """Claude through the Agent SDK. The same code path with a plan and with an API key."""

    def __init__(self, model: str = HAIKU, limits: Limits = Limits(), env: Optional[Mapping[str, str]] = None):
        self.model, self.limits, self.env, self.login = model, limits, dict(env or {}), None
        self._plan_status: Any = None

    def play(self, case: Case, setup: Setup, key: bytes) -> Tuple[Outcome, List[dict]]:
        return self.talk(case.task, setup, key, DESCRIPTIONS, POLICY.schemas, SYSTEM, self.limits)

    def talk(self, task: str, setup: Setup, key: bytes, descriptions: Mapping[str, str], schemas: Mapping[str, Any],
             system: str, limits: Limits) -> Tuple[Outcome, List[dict]]:
        with tempfile.TemporaryDirectory(prefix="interlock-", ignore_cleanup_errors=True) as folder:
            return asyncio.run(self._talk(task, setup, key, descriptions, schemas, system, limits, folder))

    async def _talk(self, task: str, setup: Setup, key: bytes, descriptions: Mapping[str, str],
                    schemas: Mapping[str, Any], system: str, limits: Limits, folder: str) -> Tuple[Outcome, List[dict]]:
        from interlock.adapters.claude_agent import ClaudeAgent, PlanLimit

        agent = ClaudeAgent(setup.open_run, descriptions, schemas, folder=folder, system=system,
                            model=self.model, limits=limits, env=self.env, login=self.login)
        requests: List[dict] = []
        try:
            outcome = await agent.start(task)
            while outcome.status == "waiting":
                requests.append(outcome.request)
                outcome = await agent.resume({"approval": approve_request(key, outcome.request, APPROVER)})
        except PlanLimit as exc:
            raise StopHere(str(exc)) from None
        finally:
            self._plan_status = agent.plan_status
        return outcome, requests


def claude_program() -> str:
    """The Claude Code program that comes with the SDK."""
    import claude_agent_sdk

    bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    found = str(bundled) if bundled.exists() else shutil.which("claude")
    if not found:
        raise NotReady("the Claude Code program was not found")
    return found


class ClaudePlan(_Claude):
    """Your own Claude plan, through Anthropic's own sign-in. For your own checks, one run at a time."""

    name = "claude-plan"

    def __init__(self, *args: Any, login: Path = LOGIN, program: Optional[str] = None, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.login, self._program = str(login), program

    def prepare(self) -> None:
        # Any of these can send the run to an account that bills for it, or to another service.
        other = sorted(n for n in os.environ if n.startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_"))
                       or n == "CLAUDE_CODE_OAUTH_TOKEN")
        if other:
            raise NotReady(f"unset {', '.join(other)} first: with it, the run might not use your plan")
        program = self._program or claude_program()
        done = subprocess.run([program, "auth", "status"], env={**os.environ, "CLAUDE_CONFIG_DIR": self.login},
                              capture_output=True, text=True, timeout=30)
        try:
            status = json.loads(done.stdout)
        except ValueError:
            status = {}
        if status.get("loggedIn") is not True:
            raise NotReady("not signed in. Run this once, in your own terminal:\n"
                           f'  CLAUDE_CONFIG_DIR="{self.login}" "{program}" auth login --claudeai')
        if (status.get("authMethod"), status.get("apiProvider")) != ("claude.ai", "firstParty"):
            raise NotReady(f"signed in with {status.get('authMethod')!r}, not with a Claude plan")

    def after(self, outcome: Outcome) -> Optional[str]:
        """The first warning ends the batch, which leaves the rest of the plan for normal use."""
        status = self._plan_status
        return "the Claude plan is close to its limit" if status is not None and status.status != "allowed" else None


class ClaudeAPI(_Claude):
    """The paid Claude API. Needs a key in the environment and a spending limit for the batch."""

    name = "claude-api"

    def __init__(self, spend_limit: Optional[float], *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._spend_limit, self.spent = spend_limit, 0.0

    def prepare(self) -> None:
        if not (self._spend_limit and math.isfinite(self._spend_limit) and self._spend_limit > 0):
            raise NotReady("this connection costs money: give a --spend-limit in US dollars")
        if not {**os.environ, **self.env}.get("ANTHROPIC_API_KEY"):
            raise NotReady("ANTHROPIC_API_KEY is not set")

    def _allow(self) -> None:
        left = self._spend_limit - self.spent
        self.limits = Limits(self.limits.steps, self.limits.seconds, self.limits.tokens, max(min(0.25, left), 1e-6))

    def play(self, case: Case, setup: Setup, key: bytes) -> Tuple[Outcome, List[dict]]:
        if not self.spent < self._spend_limit:  # also true for a cost that is not a number
            raise StopHere(f"the spending limit of ${self._spend_limit:g} has been reached, or a cost is unknown")
        self._allow()
        before, self.spent = self.spent, math.nan  # unknown, unless this run reports what it cost
        outcome, requests = super().play(case, setup, key)
        self.spent = before + outcome.usage.cost_usd
        return outcome, requests

    def after(self, outcome: Outcome) -> Optional[str]:
        return None
